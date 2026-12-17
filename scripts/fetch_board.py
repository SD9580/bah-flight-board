#!/usr/bin/env python3
"""Refresh data/board.json for the BAH lobby board from AeroDataBox.

One request per run (2 API units): BUF arrivals and departures from 90 minutes
ago to 10.5 hours ahead. Only scheduled passenger airlines on the approved list
are kept. The key comes from the AERODATABOX_KEY environment variable.

  python scripts/fetch_board.py            live pull
  python scripts/fetch_board.py raw.json   rebuild from a saved raw response (no API call)
"""
import datetime as dt, html, json, os, re, sys, urllib.request
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
# Scheduled passenger airlines at BUF, per the airport's commercial carriers page.
APPROVED = {"AA", "B6", "DL", "F9", "MX", "SY", "UA", "WN"}
CITY = {  # how each airport reads on the board
    "ATL": "Atlanta", "BNA": "Nashville", "BOS": "Boston", "BWI": "Baltimore", "CHS": "Charleston",
    "CLT": "Charlotte", "DCA": "DC-Reagan", "DEN": "Denver", "DFW": "Dallas/Ft Worth",
    "DTW": "Detroit", "EWR": "Newark", "FLL": "Fort Lauderdale", "IAD": "DC-Dulles",
    "JFK": "New York-JFK", "LAS": "Las Vegas", "LAX": "Los Angeles", "LGA": "New York-LGA",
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


# ---------- Bills home games, from ESPN's public schedule ----------
def games(now):
    out = []
    for season in (now.year, now.year - 1):   # the season that started last fall runs into January
        url = f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/buf/schedule?season={season}"
        for e in get_json(url).get("events", []):
            c = e["competitions"][0]
            home = next(x for x in c["competitors"] if x["homeAway"] == "home")["team"]
            away = next(x for x in c["competitors"] if x["homeAway"] == "away")["team"]
            when = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            if home.get("abbreviation") != "BUF" or when < now - dt.timedelta(hours=5):
                continue
            tv = ", ".join(b.get("media", {}).get("shortName", "") for b in c.get("broadcasts", []) if b.get("media"))
            g = {"opp": away.get("shortDisplayName") or away.get("displayName", ""), "date": e["date"]}
            if c.get("timeValid"):
                g.update(k=when.strftime("%Y-%m-%dT%H:%M:%SZ"), tv=("On " + tv) if tv else "")
            else:   # opponent and week are set, kickoff is not
                wk = (e.get("week") or {}).get("number")
                local = when.astimezone(ET)
                g.update(k=None, when=f"Week {wk}, weekend of {local:%B} {local.day - 1}\u2013{local.day}" if wk else "Date to be set",
                         tv="Kickoff time not yet set by the NFL")
            out.append(g)
        if out:
            break
    return sorted(out, key=lambda g: g["date"])

# ---------- Gates, read from the flight listing the airport shows on buffaloairport.com ----------
GATE_URL = ("https://tracker.flightview.com/FVAccess3/tools/fids/fidsDefault.asp"
            "?accCustId=BuffaloAirportWeb&fidsId=20001&fidsInit={}")


def gate_rows(page):
    """[(flight 'AA 1542', scheduled local time, gate)] from one listing page (the airport's FlightView widget)."""
    rows = []
    for r in re.split(r'<div role="row"', page)[1:]:
        cell = lambda n: re.search(r'flightValue\s+c%d[^"]*">(.*?)</div>' % n, r, re.S)
        flt, when, gate = cell(3), re.search(r"c6\"><!--dtDateTime\((\d{4}-\d\d-\d\d),(\d\d:\d\d)", r), cell(9)
        m = flt and re.fullmatch(r"([A-Z0-9]{2})(\d+)", flt.group(1).strip())
        if not (m and when and gate):
            continue
        g = html.unescape(re.sub(r"<[^>]+>", "", gate.group(1))).split("-")[-1].strip()   # 'Term. M - 23' -> '23'
        if re.fullmatch(r"[A-Z]?\d{1,2}[A-Z]?", g):
            rows.append((f"{m.group(1)} {m.group(2)}", dt.datetime.fromisoformat(f"{when.group(1)}T{when.group(2)}").replace(tzinfo=ET), g))
    return rows


def add_gates(board):
    """Fill in gates where the airport's listing has the same flight within 90 minutes of our scheduled time."""
    n = 0
    for d, view in (("dep", "departures"), ("arr", "arrivals")):
        req = urllib.request.Request(GATE_URL.format(view), headers={"User-Agent": "bah-flight-board (Buffalo Airport Hotel lobby display)"})
        with urllib.request.urlopen(req, timeout=45) as r:
            listing = gate_rows(r.read().decode("utf-8", "replace"))
        for row in board[d]:
            t = dt.datetime.fromisoformat(row["sched"].replace("Z", "+00:00"))
            near = [(abs((w - t).total_seconds()), g) for f, w, g in listing if f == row["flight"] and abs((w - t).total_seconds()) <= 5400]
            if near and not row["gate"]:
                row["gate"] = min(near)[1]
                n += 1
    return n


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
    try:
        board["games"] = games(now)
    except Exception as e:
        print("Bills schedule failed, keeping the previous list:", e)
        try:
            board["games"] = json.load(open("data/board.json")).get("games")
        except Exception:
            pass
    if len(sys.argv) == 1:
        try:
            got = add_gates(board)
            board["gateSource"] = "buffaloairport.com"
            print(f"gates found for {got} of {len(board['dep']) + len(board['arr'])} flights")
        except Exception as e:   # no gates is fine: the column just stays blank
            print("Gate listing failed, leaving gates blank:", e)
    json.dump(board, open("data/board.json", "w"), indent=1)
    print(f"{len(board['dep'])} departures, {len(board['arr'])} arrivals kept; {dropped} rows dropped")


if __name__ == "__main__":
    main()
