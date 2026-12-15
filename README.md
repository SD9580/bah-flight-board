# BAH lobby flight board

Airport-style arrivals and departures board for the Buffalo Airport Hotel lobby TV.

- `index.html` is the board. It shows a built-in sample schedule until `data/board.json` exists.
- `logos/` holds airline logos, one file per airline code (`DL.png`, `AA.png`, ...).
- `scripts/test_feeds.py` is a one-day test of flight data providers.

## Running the feed test

1. Add repository secrets (Settings, Secrets and variables, Actions): `AEROAPI_KEY` and/or `AERODATABOX_KEY`.
2. Actions, "Test flight feeds", Run workflow.
3. The report appears on the run page and in `test-results/report.md`.
