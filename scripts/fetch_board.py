#!/usr/bin/env python3
"""Refresh data/board.json for the BAH lobby board from AeroDataBox.

One request per run (2 API units): BUF arrivals and departures from 90 minutes
ago to 10.5 hours ahead. Only scheduled passenger airlines on the approved list
are kept. The key comes from the AERODATABOX_KEY environment variable.

  python scripts/fetch_board.py            live pull
  python scripts/fetch_board.py raw.json   rebuild from a saved raw response (no API call)
"""
import datetime as dt, json, os, sys, urllib.request
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
# Scheduled passenger airlines at BUF, per the airport's commercial carriers page.
APPROVED = {"AA", "B6", "DL", "F9", "MX", "SY", "UA", "WN"}
CITY = {  # how each airport reads on the board
    "ATL": "Atlanta", "BNA": "Nashville", "BOS": "Boston", "BWI": "Baltimore", "CHS": "Charleston",
    "CLT": "Charlotte", "DCA": "Washington-Reagan", "DEN": "Denver", "DFW": "Dallas/Fort Worth",
    "DTW": "Detroit", "EWR": "Newark", "FLL": "Fort Lauderdale", "IAD": "Washington-Dulles",
    "JFK": "New York-JFK", "LAS": "Las Vegas", "LAX": "Los Angeles", "LGA": "New York-LaGuardia",
    "MCO": "Orlando", "MDW": "Chicago-Midway", "MIA": "Miami", "MSP": "Minneapolis", "MYR": "Myrtle Beach",
    "ORD": "Chicago-O'Hare", "PHL": "Philadelphia", "PHX": "Phoenix", "RDU": "Raleigh-Durham",
    "RSW": "Fort Myers", "SJU": "San Juan", "SRQ": "Sarasota", "TPA": "Tampa",
}


def iso(t):
    """'2026-12-15 15:00Z' -> '2026-12-15T15:00:00Z' (None stays None)."""
    u = (t or {}).get("utc")
    return u.replace(" ", "T").replace("Z", ":00Z") if u else None


def build(pages, now):
    out, seen = {"dep": [], "arr": []}, set()
    dropped = 0
    for page in pages:
        for key, d in (("departures", "dep"), ("arrivals", "arr")):
            for f in page.get(key) or []:
                air = f.get("airline") or {}
                code = air.get("iata") or ""
                here = f.get("departure" if d == "dep" else "arrival") or f.get("movement") or {}
                there = f.get("arrival" if d == "dep" else "departure") or f.get("movement") or {}
                sched = iso(here.get("scheduledTime"))
                ok = (code in APPROVED and not f.get("isCargo") and f.get("codeshareStatus") != "IsCodeshared"
                      and sched and (f.get("number") or "").startswith(code + " "))
                if not ok:
                    dropped += 1
                    continue
                if (d, f["number"], sched) in seen:
                    continue
                seen.add((d, f["number"], sched))
                ap = there.get("airport") or {}
                status = f.get("status") or ""
                row = {"type": "passenger", "code": code, "flight": f["number"],
                       "city": CITY.get(ap.get("iata"), ap.get("municipalityName") or ap.get("name") or ap.get("iata") or ""),
                       "gate": here.get("gate") or "", "sched": sched,
                       "est": iso(here.get("runwayTime")) or iso(here.get("revisedTime")) or sched,
                       "cancelled": status == "Canceled"}
                if status == "CanceledUncertain":  # the feed is not sure; do not show it as on time
                    row.update(status="See airline", statusClass="warn")
                out[d].append(row)
    for d in out:
        out[d].sort(key=lambda r: r["sched"])
    return {"updated": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "AeroDataBox",
            "dep": out["dep"], "arr": out["arr"]}, dropped


# ---------- Amtrak (Buffalo-Depew), from the Amtraker community feed ----------
TRAIN_TO = {"New York Penn": "New York", "Chicago Union": "Chicago", "Toronto Union": "Toronto", "Boston South": "Boston"}
TIMETABLE = "data/amtrak-timetable.json"   # scheduled Depew times learned from the live feed


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "bah-flight-board (Buffalo Airport Hotel lobby display)"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.load(r)


def trains(now):
    """Next trains at Depew. Running trains come live; trains not yet running come from the learned timetable."""
    base = "https://api-v3.amtraker.com/v3"
    try:
        table = json.load(open(TIMETABLE))
    except Exception:
        table = {}
    rows = []
    for tid in get_json(f"{base}/stations/BUF").get("BUF", {}).get("trains", []):
        num = tid.split("-")[0]
        for run in get_json(f"{base}/trains/{tid}").get(num, []):
            stop = next((s for s in run.get("stations", []) if s.get("code") == "BUF"), None)
            if run.get("trainID") != tid or not stop or not stop.get("schDep"):
                continue
            sch = dt.datetime.fromisoformat(stop["schDep"])
            est = dt.datetime.fromisoformat(stop.get("dep") or stop["schDep"])
            name, to = run.get("routeName", ""), TRAIN_TO.get(run.get("destName"), run.get("destName", ""))
            table[num] = {"name": name, "to": to, "time": sch.astimezone(ET).strftime("%H:%M")}
            rows.append({"no": num, "name": name, "to": to, "sched": sch.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "late": max(0, round((est - sch).total_seconds() / 60)), "live": True})
    live = {(r["no"], r["sched"][:10]) for r in rows}
    for num, t in table.items():   # fill in trains that have not started their run yet
        hh, mm = map(int, t["time"].split(":"))
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += dt.timedelta(days=1)
        u = nxt.astimezone(dt.timezone.utc)
        near = any(r["no"] == num and abs((dt.datetime.fromisoformat(r["sched"].replace("Z", "+00:00")) - u).total_seconds()) < 3 * 3600 for r in rows)
        if not near:
            rows.append({"no": num, "name": t["name"], "to": t["to"], "sched": u.strftime("%Y-%m-%dT%H:%M:%SZ"), "late": 0, "live": False})
    os.makedirs("data", exist_ok=True)
    json.dump(table, open(TIMETABLE, "w"), indent=1, sort_keys=True)
    return sorted(rows, key=lambda r: r["sched"])


def main():
    now = dt.datetime.now(ET)
    if len(sys.argv) > 1:
        pages = json.load(open(sys.argv[1]))
    else:
        a, b = now - dt.timedelta(minutes=90), now + dt.timedelta(minutes=630)
        url = ("https://aerodatabox.p.rapidapi.com/flights/airports/iata/BUF/"
               f"{a:%Y-%m-%dT%H:%M}/{b:%Y-%m-%dT%H:%M}"
               "?withLeg=true&direction=Both&withCancelled=true&withCodeshared=false&withCargo=false&withPrivate=false&withLocation=false")
        req = urllib.request.Request(url, headers={"X-RapidAPI-Key": os.environ["AERODATABOX_KEY"],
                                                   "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"})
        with urllib.request.urlopen(req, timeout=60) as r:
            pages = [json.load(r)]
    board, dropped = build(pages, now)
    if not board["dep"] and not board["arr"]:
        sys.exit("Feed returned no airline flights; keeping the previous board.json")  # fail loudly, never publish an empty board
    os.makedirs("data", exist_ok=True)
    try:
        board["trains"] = trains(now)
    except Exception as e:   # a train-feed problem must never blank the flights
        print("Train feed failed, keeping the previous train list:", e)
        try:
            board["trains"] = json.load(open("data/board.json")).get("trains")
        except Exception:
            pass
    json.dump(board, open("data/board.json", "w"), indent=1)
    print(f"{len(board['dep'])} departures, {len(board['arr'])} arrivals kept; {dropped} rows dropped")


if __name__ == "__main__":
    main()
