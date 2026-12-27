#!/usr/bin/env python3
"""Refresh data/board.json for the BAH lobby board.

Flights, times, statuses and gates come from the listing the airport shows on
buffaloairport.com. If that fails, one AeroDataBox request is used instead
(2 API units; key in the AERODATABOX_KEY environment variable). Only scheduled
passenger airlines on the approved list are kept.

  python scripts/fetch_board.py            live pull
  python scripts/fetch_board.py raw.json   rebuild from a saved raw response (no API call)
"""
import datetime as dt, html, json, math, os, re, sys, urllib.request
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


# ---------- Amtrak, first choice: the Intercity Rail Map (asm.transitdocs.com), which carries train positions ----------
ASM_URL = "https://asm-backend.transitdocs.com/station/BUF"
DEPEW = (42.907017, -78.726584)
ASM_TO = {"NYP": "New York", "CHI": "Chicago", "NFL": "Niagara Falls", "TWO": "Toronto", "BOS": "Boston"}


def miles_from_depew(loc):
    if not loc or loc.get("latitude") is None:
        return None
    la1, lo1, la2, lo2 = map(math.radians, (DEPEW[0], DEPEW[1], loc["latitude"], loc["longitude"]))
    a = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return round(3958.8 * 2 * math.asin(math.sqrt(a)), 2)


def trains_live(now):
    """Trains at Depew with where each one is: 'enroute', 'station' (arrived, not yet left) or 'departed'."""
    z = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = get_json(ASM_URL)
    try:
        table = json.load(open(TIMETABLE))
    except Exception:
        table = {}
    rows = []
    for group in ("incoming", "passed"):
        for tr in data.get(group) or []:
            stop = next((s for s in tr.get("stops", []) if s.get("code") == "BUF"), None)
            if not stop or not stop.get("sched_depart") or stop.get("canceled") or tr.get("destination") == "BUF":
                continue
            arr, dep = stop.get("arrive") or {}, stop.get("depart") or {}
            late_s = -(dep.get("variance") or 0)            # the feed counts lateness as a negative number
            if stop["sched_depart"] + late_s < now.timestamp() - 15 * 60:
                continue                                    # left more than 15 minutes ago
            state = "departed" if dep.get("type") == "ACTUAL" else "station" if arr.get("type") == "ACTUAL" else "enroute"
            num, name, to = str(tr["number"]), tr.get("name", ""), ASM_TO.get(tr.get("destination"), tr.get("destination", ""))
            local = dt.datetime.fromtimestamp(stop["sched_depart"], ET)
            table[num] = {"name": name, "to": to, "time": local.strftime("%H:%M")}
            row = {"no": num, "name": name, "to": to, "sched": z(stop["sched_depart"]), "late": max(0, round(late_s / 60)),
                   "live": True, "state": state}
            if stop.get("sched_arrive") or arr:
                row["arr"] = z((stop.get("sched_arrive") or stop["sched_depart"]) - (arr.get("variance") or 0))
            if state == "enroute" and miles_from_depew(tr.get("location")) is not None:
                row["miles"] = miles_from_depew(tr.get("location"))      # straight-line miles at the time of the position report
                if tr["location"].get("speed") is not None and tr.get("last_updated"):
                    row["mph"], row["posAt"] = round(tr["location"]["speed"], 1), z(tr["last_updated"])
            rows.append(row)
    for num, t in table.items():   # trains that have not started their run yet come from the learned timetable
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


def best_trains(now):
    try:
        return trains_live(now), "Intercity Rail Map"
    except Exception as e:
        print("Intercity Rail Map failed, using Amtraker:", e)
        return trains(now), "Amtraker"


def train_near(now):
    """True when a tracked train is due at Depew soon, is at the platform, or has only just left."""
    try:
        rows = json.load(open("data/board.json")).get("trains") or []
    except Exception:
        return False
    for r in rows:
        if not r.get("live") or r.get("state") == "departed":
            continue
        t = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        dep = t(r["sched"]) + dt.timedelta(minutes=r.get("late") or 0)
        arr = t(r["arr"]) if r.get("arr") else dep
        if arr - dt.timedelta(minutes=50) <= now <= dep + dt.timedelta(minutes=10):   # covers the 45 minutes the board counts down the distance
            return True
    return False


def trains_only(now):
    """Quick pass between full refreshes: re-pull trains while one is near Depew and NFL scores while a game is on.
    Prints 'changed' if it wrote."""
    near, live = train_near(now), game_live(now)
    if not (near or live):
        return
    board = json.load(open("data/board.json"))
    if near:
        board["trains"], board["trainSource"] = best_trains(now)
    if live:
        ok = False
        for put in (lambda: board.setdefault("ticker", {}).__setitem__("scores", scores()),
                    lambda: board.__setitem__("sabresScores", sabres_scores())):
            try:
                put()
                ok = True
            except Exception:
                pass
        if not (ok or near):
            return
    json.dump(board, open("data/board.json", "w"), indent=1)
    print("changed")


# ---------- Weather at the airport: the National Weather Service's latest observation for station KBUF ----------
WEATHER_URL = "https://api.weather.gov/stations/KBUF/observations/latest"
COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def weather(now):
    p = get_json(WEATHER_URL)["properties"]
    val = lambda k: (p.get(k) or {}).get("value")
    if val("temperature") is None:
        raise ValueError("observation has no temperature")
    f = lambda c: round(c * 9 / 5 + 32)
    w = {"temp": f(val("temperature")), "desc": p.get("textDescription") or "", "at": p["timestamp"].replace("+00:00", "Z")}
    mph = round(val("windSpeed") / 1.609344) if val("windSpeed") is not None else None
    if mph is not None:
        calm = mph < 3 or val("windDirection") is None
        w["wind"] = "Calm" if calm else f"{COMPASS[round(val('windDirection') / 45) % 8]} {mph} mph"
    feels = val("windChill") if val("windChill") is not None else val("heatIndex")
    if feels is not None and abs(f(feels) - w["temp"]) >= 3:
        w["feels"] = f(feels)
    return w


# ---------- Ticker: live NFL scores (ESPN), national headlines (PBS NewsHour), weather alerts (NWS) ----------
SCORES_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
NEWS_URL, NEWS_SOURCE = "https://www.pbs.org/newshour/feeds/rss/headlines", "PBS NewsHour"
ALERTS_URL = "https://api.weather.gov/alerts/active?point=42.9405,-78.7322"   # the airport


NHL_SCORES_URL = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard"


def scores(url=SCORES_URL):
    """Games on a scoreboard (NFL by default): [{away, home, as, hs, state ('pre', 'in' or 'post'), detail, k (start)}]."""
    out = []
    for e in get_json(url).get("events", []):
        c = e["competitions"][0]
        side = {x["homeAway"]: x for x in c["competitors"]}
        st = c["status"]["type"]
        out.append({"away": side["away"]["team"]["abbreviation"], "home": side["home"]["team"]["abbreviation"],
                    "as": int(side["away"].get("score") or 0), "hs": int(side["home"].get("score") or 0),
                    "state": st.get("state", "pre"), "detail": st.get("shortDetail", ""), "k": e["date"]})
    return out


def headlines():
    req = urllib.request.Request(NEWS_URL, headers={"User-Agent": "bah-flight-board (Buffalo Airport Hotel lobby display)"})
    with urllib.request.urlopen(req, timeout=45) as r:
        page = r.read().decode("utf-8", "replace")
    out = []
    for item in re.findall(r"<item>(.*?)</item>", page, re.S):
        m = re.search(r"<title>(.*?)</title>", item, re.S)
        title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)))).strip() if m else ""
        if 20 <= len(title) <= 140 and not re.match(r"(?i)(watch|live|listen|full transcript)\b", title) and title not in out:
            out.append(title)
    if not out:
        raise ValueError("no headlines in the feed")
    return out[:10]


def alerts():
    """Active National Weather Service alerts covering the airport, most severe first."""
    rank = {"Extreme": 0, "Severe": 1, "Moderate": 2, "Minor": 3}
    feats = [f["properties"] for f in get_json(ALERTS_URL).get("features", [])]
    feats.sort(key=lambda a: rank.get(a.get("severity"), 4))
    out = []
    for a in feats:
        text = a.get("event", "")
        end = a.get("ends") or a.get("expires")
        if end:
            local = dt.datetime.fromisoformat(end).astimezone(ET)
            text += f" until {local:%a} {local.hour % 12 or 12}:{local:%M} {'AM' if local.hour < 12 else 'PM'}"
        if text and text not in out:
            out.append(text)
    return out[:3]


def ticker(now, prev=None):
    """Each part keeps its previous value if its feed fails, so one bad feed never empties the ticker."""
    t = dict(prev or {})
    for key, pull in (("scores", scores), ("news", headlines), ("alerts", alerts)):
        try:
            t[key] = pull()
        except Exception as e:
            print(f"Ticker {key} failed, keeping the previous list:", e)
    t["newsSource"] = NEWS_SOURCE
    return t


def sabres_scores():
    """Today's Sabres game from the NHL scoreboard, for the live score on the game day card."""
    return [g for g in scores(NHL_SCORES_URL) if "BUF" in (g["away"], g["home"])]


def game_live(now):
    """True while an NFL game or the Sabres game is in progress or starts within 10 minutes."""
    try:
        board = json.load(open("data/board.json"))
        games = ((board.get("ticker") or {}).get("scores") or []) + (board.get("sabresScores") or [])
    except Exception:
        return False
    soon = lambda g: g["state"] == "pre" and dt.timedelta(0) <= dt.datetime.fromisoformat(g["k"].replace("Z", "+00:00")) - now <= dt.timedelta(minutes=10)
    late = lambda g: g["state"] == "pre" and dt.timedelta(0) < now - dt.datetime.fromisoformat(g["k"].replace("Z", "+00:00")) <= dt.timedelta(hours=5)
    return any(g["state"] == "in" or soon(g) or late(g) for g in games)


# ---------- Bills home games, from ESPN's public schedule ----------
_schedules = {}


def games(now, sport="football/nfl", label="Kickoff", at_home=True):
    """Upcoming Buffalo games from ESPN's schedule for one team (Bills by default): home games, or away games."""
    out = []
    seasons = (now.year, now.year - 1) if sport == "football/nfl" else (None,)   # NFL seasons are named for the fall they start
    for season in seasons:
        url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/teams/buf/schedule" + (f"?season={season}" if season else "")
        if url not in _schedules:
            _schedules[url] = get_json(url)
        for e in _schedules[url].get("events", []):
            c = e["competitions"][0]
            home = next(x for x in c["competitors"] if x["homeAway"] == "home")["team"]
            away = next(x for x in c["competitors"] if x["homeAway"] == "away")["team"]
            when = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            if (home.get("abbreviation") == "BUF") != at_home or when < now - dt.timedelta(hours=5):
                continue
            tv = ", ".join([b.get("media", {}).get("shortName", "") for b in c.get("broadcasts", []) if b.get("media")][:3])
            other = away if at_home else home
            g = {"opp": other.get("shortDisplayName") or other.get("displayName", ""), "date": e["date"]}
            if not at_home:
                v = c.get("venue") or {}
                place = ", ".join(x for x in (v.get("fullName"), (v.get("address") or {}).get("city")) if x)
                g.update(away=True, venue=place)
            if c.get("timeValid"):
                g.update(k=when.strftime("%Y-%m-%dT%H:%M:%SZ"), tv=("On " + tv) if tv else "")
            else:   # opponent is set, start time is not
                wk = (e.get("week") or {}).get("number")
                local = when.astimezone(ET)
                g.update(k=None, when=f"Week {wk}, weekend of {local:%B} {local.day - 1}\u2013{local.day}" if wk else "Date to be set",
                         tv=f"{label} time not yet set")
            out.append(g)
        if out:
            break
    return sorted(out, key=lambda g: g["date"])[:12 if at_home else 3]

# ---------- Flights as the airport itself lists them on buffaloairport.com (its FlightView widget) ----------
LISTING_URL = ("https://tracker.flightview.com/FVAccess3/tools/fids/fidsDefault.asp"
               "?accCustId=BuffaloAirportWeb&fidsId=20001&fidsInit={}")
UA = {"User-Agent": "bah-flight-board (Buffalo Airport Hotel lobby display)"}


def listing_rows(page):
    """One dict per flight row of a listing page: flight, far airport, city, scheduled, updated, status, gate."""
    rows = []
    for r in re.split(r'<div role="row"', page)[1:]:
        def cell(n):
            m = re.search(r'flightValue\s+c%d([^"]*)">(.*?)</div>' % n, r, re.S)
            return (m.group(1).strip(), m.group(2)) if m else ("", "")
        def when(n):
            m = re.search(r"dtDateTime\((\d{4}-\d\d-\d\d),(\d\d:\d\d)", cell(n)[1])
            return dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}").replace(tzinfo=ET) if m else None
        text = lambda s: html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", "", s, flags=re.S)).replace("\xa0", " ").strip()
        flt = re.fullmatch(r"([A-Z0-9]{2})(\d+)", text(cell(3)[1]))
        ends = re.search(r"ffDtNm\('[^']*','[^']*','[^']*','(\w*)','(\w*)'", r)
        if not (flt and when(6)):
            continue
        gate = text(cell(9)[1]).split("-")[-1].strip()   # 'Term. M - 23' -> '23'
        rows.append({"code": flt.group(1), "flight": f"{flt.group(1)} {flt.group(2)}",
                     "ends": ends.groups() if ends else ("", ""), "place": text(cell(4)[1]).split(",")[0],
                     "sched": when(6), "upd": when(7), "status": (cell(8)[0] + " " + text(cell(8)[1])).lower(),
                     "gate": gate if re.fullmatch(r"[A-Z]?\d{1,2}[A-Z]?", gate) else ""})
    return rows


def fetch_listing(view):
    with urllib.request.urlopen(urllib.request.Request(LISTING_URL.format(view), headers=UA), timeout=45) as r:
        return listing_rows(r.read().decode("utf-8", "replace"))


def airport_board(now, pages=None):
    """The board built from the airport's own listing: same flights, times, statuses and gates its website shows."""
    z = lambda t: t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out, dropped = {"dep": [], "arr": []}, 0
    for d, view in (("dep", "departures"), ("arr", "arrivals")):
        listing = listing_rows(pages[view]) if pages else fetch_listing(view)
        if len(listing) < 5:
            raise ValueError(f"airport {view} listing has only {len(listing)} rows")
        seen = set()
        for f in listing:
            est = f["upd"] or f["sched"]
            recent = max(f["sched"], est) >= now - dt.timedelta(hours=2) and f["sched"] <= now + dt.timedelta(hours=12)
            if f["code"] not in APPROVED or not recent or (f["flight"], f["sched"]) in seen:
                dropped += 1
                continue
            seen.add((f["flight"], f["sched"]))
            far = f["ends"][1 if d == "dep" else 0]
            row = {"type": "passenger", "code": f["code"], "flight": f["flight"], "city": CITY.get(far, f["place"] or far),
                   "gate": f["gate"], "sched": z(f["sched"]), "est": z(est), "cancelled": "cancel" in f["status"]}
            if "divert" in f["status"]:
                row.update(status="Diverted", statusClass="warn")
            out[d].append(row)
        out[d].sort(key=lambda r: r["sched"])
    return {"updated": z(now), "source": "buffaloairport.com", "dep": out["dep"], "arr": out["arr"]}, dropped


def add_gates(board):
    """Backup path only: fill gates into an AeroDataBox board where the airport lists the same flight within 90 minutes."""
    n = 0
    for d, view in (("dep", "departures"), ("arr", "arrivals")):
        listing = fetch_listing(view)
        for row in board[d]:
            t = dt.datetime.fromisoformat(row["sched"].replace("Z", "+00:00"))
            near = [(abs((f["sched"] - t).total_seconds()), f["gate"]) for f in listing
                    if f["flight"] == row["flight"] and f["gate"] and abs((f["sched"] - t).total_seconds()) <= 5400]
            if near and not row["gate"]:
                row["gate"] = min(near)[1]
                n += 1
    return n


def aerodatabox_board(now):
    a, b = now - dt.timedelta(minutes=90), now + dt.timedelta(minutes=630)
    url = ("https://aerodatabox.p.rapidapi.com/flights/airports/iata/BUF/"
           f"{a:%Y-%m-%dT%H:%M}/{b:%Y-%m-%dT%H:%M}"
           "?withLeg=true&direction=Both&withCancelled=true&withCodeshared=false&withCargo=false&withPrivate=false&withLocation=false")
    req = urllib.request.Request(url, headers={"X-RapidAPI-Key": os.environ["AERODATABOX_KEY"],
                                               "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"})
    with urllib.request.urlopen(req, timeout=60) as r:
        board, dropped = build([json.load(r)], now)
    try:
        if add_gates(board):
            board["gateSource"] = "buffaloairport.com"
    except Exception as e:
        print("Gate listing failed, leaving gates blank:", e)
    return board, dropped


def main():
    now = dt.datetime.now(ET)
    if sys.argv[1:] == ["trains"]:
        return trains_only(now)
    if len(sys.argv) > 1:   # rebuild from a saved AeroDataBox response
        board, dropped = build(json.load(open(sys.argv[1])), now)
    else:
        try:   # first choice: the airport's own listing (no API units)
            board, dropped = airport_board(now)
        except Exception as e:   # backup: AeroDataBox (2 units)
            print("Airport listing failed:", e)
            try:   # the backup costs API units, so use it at most about once an hour
                last = dt.datetime.fromisoformat(json.load(open("data/board.json"))["updated"].replace("Z", "+00:00"))
            except Exception:
                last = None
            if last and now - last < dt.timedelta(minutes=55):
                sys.exit("Keeping the current board; the AeroDataBox backup runs once the data is 55 minutes old")
            board, dropped = aerodatabox_board(now)
    if not board["dep"] and not board["arr"]:
        sys.exit("Feed returned no airline flights; keeping the previous board.json")  # fail loudly, never publish an empty board
    os.makedirs("data", exist_ok=True)
    try:
        board["trains"], board["trainSource"] = best_trains(now)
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
    try:
        board["sabres"] = games(now, "hockey/nhl", "Puck drop")
    except Exception as e:
        print("Sabres schedule failed, keeping the previous list:", e)
        try:
            board["sabres"] = json.load(open("data/board.json")).get("sabres")
        except Exception:
            pass
    try:
        previous = json.load(open("data/board.json")).get("ticker")
    except Exception:
        previous = None
    for key, args in (("billsAway", ("football/nfl", "Kickoff")), ("sabresAway", ("hockey/nhl", "Puck drop"))):
        try:
            board[key] = games(now, *args, at_home=False)
        except Exception as e:
            print(f"{key} schedule failed:", e)
    board["ticker"] = ticker(now, previous)
    try:
        board["sabresScores"] = sabres_scores()
    except Exception as e:
        print("Sabres score failed:", e)
    try:
        board["weather"] = weather(now)
    except Exception as e:
        print("Weather pull failed:", e)
        try:
            board["weather"] = json.load(open("data/board.json")).get("weather")
        except Exception:
            pass
    json.dump(board, open("data/board.json", "w"), indent=1)
    print(f"{board['source']}: {len(board['dep'])} departures, {len(board['arr'])} arrivals kept; {dropped} rows dropped")


if __name__ == "__main__":
    main()
