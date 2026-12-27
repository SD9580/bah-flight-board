# BAH lobby flight board

An airport-style information board for the Buffalo Airport Hotel lobby TV (4600 Genesee St). It shows departures and arrivals at Buffalo Niagara International Airport, Amtrak trains at Buffalo-Depew, Bills and Sabres game day information, the airport weather, and a ticker of NFL scores and national headlines.

**Live board:** https://sd9580.github.io/bah-flight-board/

The board is one web page. Any browser pointed at that address shows it, which is how the lobby TV's Radiant box displays it.

## How it works

There are two halves, and they only meet through one data file.

1. **The page** (`index.html`) draws the board. Once a minute it re-reads `data/board.json` and redraws. It never talks to an airline, Amtrak, or ESPN itself.
2. **The data job** (`scripts/fetch_board.py`, run by GitHub Actions) gathers everything from the outside sources, writes `data/board.json`, and commits it to this repository. GitHub Pages then serves the new file.

```
outside sources  ->  fetch_board.py (GitHub Actions)  ->  data/board.json  ->  index.html on the TV
```

If the data job stops, the page keeps showing the last data it has and flags it as out of date after 45 minutes.

## Where the data comes from

| What | Source | Notes |
|---|---|---|
| Flights, times, statuses, gates | The flight listing on buffaloairport.com (its FlightView widget) | Read as a plain web page. No key, no cost. |
| Flights (backup only) | AeroDataBox, through RapidAPI | Used only when the airport listing fails, at most once an hour. Needs the `AERODATABOX_KEY` secret. 2 units a pull, 400 free a month. No gates. |
| Trains, with position and speed | Intercity Rail Map (asm.transitdocs.com) | Unofficial, one-person site. Only answers server requests, so the page cannot read it directly. |
| Trains (backup only) | Amtraker | No position data, so statuses fall back to the clock. |
| Bills and Sabres schedules, live scores, NFL scoreboard | ESPN's public feeds | No key. |
| Airport weather | National Weather Service, station KBUF | Reports about once an hour. |
| Weather alerts | National Weather Service, alerts for the airport's location | Shown in the ticker only when one is active. |
| Headlines | PBS NewsHour headline feed | Top 10, labeled with the source. |
| Drive times | **Sample numbers** (24 min Bills, 18 min Sabres) | Not wired to live traffic yet. The board shows "DRIVE TIME IS A SAMPLE". |

Only scheduled passenger airlines on the approved list appear: American, Breeze, Delta, Frontier, JetBlue, Southwest, Sun Country, and United. Cargo, charter, and private flights are dropped.

## How the refresh runs

GitHub's built-in scheduler never started this job reliably, so the job keeps itself going:

1. A run pulls all the data and publishes it.
2. It waits about 13 minutes. During the wait, every 2 minutes, it checks whether a train is within 50 minutes of Depew or a Bills, Sabres, or NFL game is on. If so, it re-pulls just the trains or scores and publishes them.
3. It starts the next run, then ends.

So a full refresh happens about every 15 minutes, and trains and scores refresh every 2 minutes when it matters.

- **To stop it:** Actions tab, open the run in progress, Cancel.
- **To start it:** Actions tab, "Update flight board", Run workflow.
- **Backstop:** the workflow also has a once-a-day schedule (4:50 AM Eastern) to restart a broken chain. It depends on the same GitHub scheduler that proved unreliable, so do not count on it.
- **Keep the repository public.** The job occupies a GitHub runner around the clock, which is free only for public repositories.

Design changes reach a screen on their own: every 10 minutes the page checks whether the published version differs from the one it is running, and reloads if so.

## What is on the board

### Departures and arrivals

- 10 rows per panel, sorted by city, paging every 12 seconds when there are more.
- Departures show from 30 minutes after departure to 3 hours ahead; arrivals from 30 minutes after landing to 2 hours ahead.
- The time column always shows the **scheduled** time. Changes appear in the status column.

| Status | When |
|---|---|
| On time | Expected time is within 10 minutes of schedule |
| Now 5:54 PM | Delayed 10 minutes or more; shows the new time |
| Boarding | Departure expected within 35 minutes. This is worked out from the clock; the airport does not publish a boarding status. |
| Boarding, with "Departs 4:41 PM" underneath | A delayed flight that is now boarding |
| Departed / Landed | Expected time has passed |
| Cancelled | From the airport listing |

### Amtrak (Buffalo-Depew)

The next three trains. Trains that have not started their run yet come from a timetable the job learns from the live feed (`data/amtrak-timetable.json`) and show "Scheduled".

| Status | When |
|---|---|
| On time / 12 min late | Running, more than 7 miles or 7 minutes out |
| Distance beside the status ("37.3 mi") | Train is due within 45 minutes. Counts down once a second from the last reported position and speed. Straight-line distance, so it reads slightly short. |
| Arriving | Within 7 miles or 7 minutes |
| Boarding | The feed reports the train has arrived at Depew |
| All aboard | Last 2 minutes before expected departure, held while the train is still at the platform |
| Departed | The feed reports it left |

The feed's positions update about every 3 minutes and lag reality by 2 to 3 minutes.

### Game day card

Alternates between the Bills and the Sabres every 15 seconds.

- **Normally:** the next home game, a countdown, the broadcaster, the drive time, and "Leave the hotel by" (60 minutes before kickoff plus the drive for the Bills, 45 for the Sabres).
- **Away games:** take over the card 5 hours before they start, with a countdown and "Watch on" in place of the drive time.
- **Once any game starts:** the countdown becomes the live score with the period and clock.
- **After the final:** the final score stays until 4 hours after the start time, then the card returns to the next home game.
- If one team has no upcoming game, the card shows only the other.

### Weather

Beside the clock: temperature, conditions, wind, and "Feels like" when it differs by 3 degrees or more. Hidden if the reading is more than 3 hours old.

### Ticker

Scrolls along the bottom, in this order:

1. Weather alerts, when any are active.
2. NFL scores: games in progress, then finals from the past 24 hours. No upcoming games.
3. Headlines from PBS NewsHour.
4. The courtesy disclaimer and data credits.

New content swaps in when a pass finishes, so the scroll does not jump. A warning chip (sample drive time, out-of-date data) stays fixed at the right end.

## Files

| Path | What it is |
|---|---|
| `index.html` | The whole board: layout, styles, and logic in one file. The hotel logo is embedded in it. |
| `data/board.json` | The data the page reads. Rewritten by the job; do not edit by hand. |
| `data/amtrak-timetable.json` | Scheduled Depew times the job has learned from the train feed. |
| `scripts/fetch_board.py` | Gathers all data and writes `board.json`. Run with `trains` as an argument, it does only the quick train-and-scores pass. |
| `.github/workflows/update-board.yml` | The self-restarting refresh job. |
| `logos/` | Airline logos named by airline code (`DL.png`, `WN.svg`), plus Amtrak, Bills, and Sabres. |
| `scripts/test_feeds.py`, `.github/workflows/test-feeds.yml`, `test-results/` | A one-day comparison of flight data providers from the early build. Not part of the running board. |

## Settings you can change

All of these are near the top of the script section in `index.html`, each on one line.

| Setting | Now | What it does |
|---|---|---|
| `SORT` | `'city'` | `'city'` sorts A to Z; `'time'` sorts soonest first |
| `ROWS`, `PAGE_SECONDS` | 10, 12 | Rows per flight panel and seconds per page |
| `SNOW` | `false` | `true` turns the snowfall on |
| `STALE_MINUTES` | 45 | Minutes without fresh data before the out-of-date warning |
| `DEP_WINDOW`, `ARR_WINDOW` | -30 to 180, -30 to 120 | Minutes around now that a flight stays listed |
| `TRAIN_ARRIVING_MIN`, `TRAIN_ARRIVING_MILES` | 7, 7 | When a train reads "Arriving" |
| `TRAIN_DISTANCE_MIN` | 45 | Minutes before arrival that the distance appears |
| `TRAIN_ALL_ABOARD_MIN` | 2 | Minutes before departure for "All aboard" |
| `GAME_CARD_SECONDS` | 15 | Seconds each team stays on the card |
| `AWAY_LEAD_HOURS` | 5 | Hours before an away game that it takes over the card |
| `GAME_HOLD_HOURS` | 4 | Hours after start that a game stays on the card |
| `SCORE_HOURS` | 24 | How far back the ticker shows final scores |
| `TICKER_SPEED` | 85 | Ticker speed in pixels per second |

The refresh interval is `REFRESH_MINUTES` in `.github/workflows/update-board.yml` (15).

## Common changes

- **Add an airline:** add its two-letter code to `APPROVED` in `scripts/fetch_board.py`, add a line for it to `AIRLINES` in `index.html`, and put its logo in `logos/` named by that code. Use the airline's official logo file.
- **Rename a city on the board:** edit the `CITY` list in `scripts/fetch_board.py`.
- **Change the headline source:** edit `NEWS_URL` and `NEWS_SOURCE` in `scripts/fetch_board.py`. Any standard RSS feed works.
- **Change the layout or look:** edit `index.html`. The board is drawn on a fixed 1920 by 1080 canvas and scaled to fit the screen, so it is built for a 16:9 TV and is cropped on a phone.

## If something looks wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| "FLIGHT DATA MAY BE OUT OF DATE" | The refresh job has stopped | Actions tab: if no "Update flight board" run is in progress, use Run workflow |
| Gate column blank, ticker credits name AeroDataBox | The airport listing failed and the backup is in use | Usually clears by itself. If it lasts, the airport site may have changed its page. |
| Trains show "Scheduled" only, or no distances | The Intercity Rail Map feed failed or changed | The board falls back to Amtraker. Check the job's log for "Intercity Rail Map failed". |
| Weather, scores, or headlines missing | That one feed failed | Each keeps its last good value and recovers on the next pull |
| A change does not appear on the TV | The page has not reloaded yet | Wait 10 minutes, or reload the page on the box |

The job's log (Actions tab, open a run, "Pull flights, trains and games") says which sources it used and which failed.

## Known limits

- **Drive times are samples.** Live traffic through Google is planned and not built.
- **No baggage claim.** The airport's public listing does not include it.
- **Unofficial sources.** The airport listing and the train feed are read from web pages and an undocumented feed, with no agreement in place. Either can change or block the job without notice. The board is built to degrade (blank gates, clock-based train statuses) instead of breaking.
- **Scores lag live TV** by a few minutes.
- **Animation smoothness** on the lobby hardware has not been checked.

## Credits

Flight data: buffaloairport.com (AeroDataBox as backup). Train status: Intercity Rail Map and Amtraker. Schedules and scores: ESPN. Weather: National Weather Service. Headlines: PBS NewsHour. Flight and train times are shown as a courtesy; guests should confirm with their airline or Amtrak.
