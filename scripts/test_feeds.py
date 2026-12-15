#!/usr/bin/env python3
"""One-day test of flight feeds for the BAH lobby board.

Pulls a full day of Buffalo (BUF) arrivals and departures from each provider
whose key is set, saves the raw responses, and writes test-results/report.md.

Keys come from environment variables (GitHub secrets):
  AEROAPI_KEY       FlightAware AeroAPI
  AERODATABOX_KEY   AeroDataBox via RapidAPI
A provider with no key is skipped.
"""
import datetime as dt, json, os, sys, time, urllib.parse, urllib.request
from collections import Counter
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
OUT = "test-results"
MAINLINE = {"AA", "DL", "UA", "WN", "B6", "F9", "MX", "AS", "NK", "G4", "SY"}
BIG3 = {"AA": "AAL", "DL": "DAL", "UA": "UAL"}
REGIONAL = {  # operator code -> brands it flies for
    "9E": ["DL"], "MQ": ["AA"], "PT": ["AA"], "OH": ["AA"], "C5": ["UA"], "G7": ["UA"], "YV": ["UA"],
    "YX": ["AA", "DL", "UA"], "OO": ["AA", "DL", "UA", "AS"],
}
ICAO2IATA = {"EDV": "9E", "ENY": "MQ", "PDT": "PT", "JIA": "OH", "UCA": "C5", "GJS": "G7", "ASH": "YV",
             "RPA": "YX", "SKW": "OO", "AAL": "AA", "DAL": "DL", "UAL": "UA", "SWA": "WN", "JBU": "B6",
             "FFT": "F9", "MXY": "MX"}
calls = Counter()


def get(url, headers, provider):
    calls[provider] += 1
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


# ---------- FlightAware AeroAPI ----------
def aeroapi(day_start, day_end):
    key = os.environ.get("AEROAPI_KEY")
    if not key:
        return None
    base, rows, raw = "https://aeroapi.flightaware.com/aeroapi", [], {}
    q = urllib.parse.urlencode({"start": day_start.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "end": day_end.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    for kind, direction in (("scheduled_departures", "dep"), ("scheduled_arrivals", "arr")):
        url, pages = f"{base}/airports/KBUF/flights/{kind}?{q}", []
        while url and len(pages) < 40:
            page = get(url, {"x-apikey": key}, "aeroapi")
            pages.append(page)
            nxt = (page.get("links") or {}).get("next")
            url = base + nxt if nxt else None
            time.sleep(7)  # personal tier allows about 10 result sets a minute
        raw[kind] = pages
        for page in pages:
            for f in page.get(kind, []):
                other = f.get("destination") if direction == "dep" else f.get("origin")
                op = f.get("operator_iata") or ICAO2IATA.get(f.get("operator") or "", f.get("operator") or "")
                rows.append({
                    "dir": direction, "operator": op, "ident": f.get("ident_iata") or f.get("ident"),
                    "number": f.get("flight_number"), "city": (other or {}).get("code_iata") or (other or {}).get("code"),
                    "codeshares": f.get("codeshares_iata") or f.get("codeshares") or [],
                    "kind": f.get("type"), "gate": f.get("gate_origin") if direction == "dep" else f.get("gate_destination"),
                    "sched": f.get("scheduled_out") or f.get("scheduled_off") or f.get("scheduled_in") or f.get("scheduled_on"),
                    "est": f.get("estimated_out") or f.get("estimated_in"), "status": f.get("status"),
                })
    return rows, raw


# ---------- AeroDataBox (RapidAPI) ----------
def aerodatabox(day_start, day_end):
    key = os.environ.get("AERODATABOX_KEY")
    if not key:
        return None
    headers = {"X-RapidAPI-Key": key, "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"}
    rows, raw, t = [], [], day_start
    while t < day_end:  # the endpoint takes windows of at most 12 hours
        t2 = min(t + dt.timedelta(hours=12), day_end)
        url = (f"https://aerodatabox.p.rapidapi.com/flights/airports/iata/BUF/"
               f"{t.strftime('%Y-%m-%dT%H:%M')}/{t2.strftime('%Y-%m-%dT%H:%M')}"
               "?withLeg=true&direction=Both&withCancelled=true&withCodeshared=true&withCargo=true&withPrivate=true&withLocation=false")
        page = get(url, headers, "aerodatabox")
        raw.append(page)
        for key_, direction in (("departures", "dep"), ("arrivals", "arr")):
            for f in page.get(key_, []) or []:
                mv = f.get("movement") or {}
                dep, arr = f.get("departure") or {}, f.get("arrival") or {}
                here = dep if direction == "dep" else arr
                there = arr if direction == "dep" else dep
                if mv:  # older response shape
                    here, there = mv, mv
                air = f.get("airline") or {}
                rows.append({
                    "dir": direction, "operator": air.get("iata") or air.get("icao") or "", "ident": f.get("number"),
                    "number": (f.get("number") or "").split(" ")[-1], "city": (there.get("airport") or {}).get("iata"),
                    "codeshares": [], "kind": "cargo" if f.get("isCargo") else f.get("codeshareStatus"),
                    "gate": here.get("gate"), "sched": (here.get("scheduledTime") or {}).get("local"),
                    "est": (here.get("revisedTime") or {}).get("local"), "status": f.get("status"),
                })
        t = t2
        time.sleep(2)
    return rows, raw


# ---------- report ----------
def brand_for(row, by_slot):
    """Which big-airline code does the feed attach to this regional flight, if any?"""
    codes = {str(c)[:2] for c in row["codeshares"]} | {ICAO2IATA.get(str(c)[:3], "") for c in row["codeshares"]}
    # some feeds list the marketing flight as a separate row at the same time and city
    for other in by_slot.get((row["dir"], row["city"], (row["sched"] or "")[:16]), []):
        if other is not row:
            codes.add((other["ident"] or "")[:2])
    return sorted(c for c in codes if c in BIG3)


def report(name, rows):
    by_slot = {}
    for r in rows:
        by_slot.setdefault((r["dir"], r["city"], (r["sched"] or "")[:16]), []).append(r)
    lines = [f"## {name}", "", f"- Requests used: **{calls[name]}**", f"- Rows returned: **{len(rows)}** "
             f"({sum(r['dir'] == 'dep' for r in rows)} departures, {sum(r['dir'] == 'arr' for r in rows)} arrivals)"]
    ops = Counter(r["operator"] or "(none)" for r in rows)
    lines += ["- Rows by operator code: " + ", ".join(f"{k} {v}" for k, v in ops.most_common()),
              "- Rows by feed's own type label: " + ", ".join(f"{k} {v}" for k, v in Counter(str(r["kind"]) for r in rows).most_common())]
    pax = [r for r in rows if r["operator"] in MAINLINE or r["operator"] in REGIONAL]
    gated = sum(bool(r["gate"]) for r in pax)
    lines += [f"- Passenger-airline rows with a gate: **{gated} of {len(pax)}**",
              f"- Passenger-airline rows with an estimated time: **{sum(bool(r['est']) for r in pax)} of {len(pax)}**",
              f"- Rows that are neither a known airline nor a known regional: **{len(rows) - len(pax)}**", ""]
    reg = [r for r in rows if r["operator"] in REGIONAL]
    solved = 0
    lines += ["### Regional flights", "", "| Dir | Time | City | Feed ident | Operator | Could be | Brand in feed |", "|---|---|---|---|---|---|---|"]
    for r in sorted(reg, key=lambda r: (r["dir"], r["sched"] or "")):
        found = brand_for(r, by_slot)
        solved += bool(found)
        lines.append(f"| {r['dir']} | {(r['sched'] or '')[11:16]} | {r['city']} | {r['ident']} | {r['operator']} | "
                     f"{'/'.join(REGIONAL[r['operator']])} | {', '.join(found) or '**none**'} |")
    multi = [r for r in reg if len(REGIONAL[r["operator"]]) > 1]
    multi_ok = sum(bool(brand_for(r, by_slot)) for r in multi)
    lines += ["", f"**Regional flights with a brand code in the feed: {solved} of {len(reg)}.** "
              f"Republic and SkyWest (the ambiguous ones): {multi_ok} of {len(multi)}.", ""]
    return "\n".join(lines)


def main():
    day = dt.datetime.now(ET).date() if len(sys.argv) < 2 else dt.date.fromisoformat(sys.argv[1])
    start = dt.datetime.combine(day, dt.time(0, 0), ET)
    end = start + dt.timedelta(days=1)
    os.makedirs(OUT, exist_ok=True)
    parts = [f"# BUF flight feed test, {day:%A %B %d, %Y}", ""]
    for name, fn in (("aeroapi", aeroapi), ("aerodatabox", aerodatabox)):
        try:
            res = fn(start, end)
        except Exception as e:  # keep going so one provider's failure doesn't hide the other
            parts += [f"## {name}", "", f"Failed after {calls[name]} requests: `{e}`", ""]
            continue
        if res is None:
            parts += [f"## {name}", "", "Skipped: no key set.", ""]
            continue
        rows, raw = res
        json.dump(raw, open(f"{OUT}/{name}-raw-{day}.json", "w"))
        json.dump(rows, open(f"{OUT}/{name}-rows-{day}.json", "w"), indent=1)
        parts.append(report(name, rows))
    open(f"{OUT}/report.md", "w").write("\n".join(parts))
    print("\n".join(parts))


if __name__ == "__main__":
    main()
