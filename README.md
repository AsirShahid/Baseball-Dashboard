# Baseball

A fast baseball stats site: every MLB (and other major-league) season from 1871 on, from
FanGraphs' leaderboards. Server-rendered pages, plain CSS and JavaScript, SVG charts; no
front-end framework. Live at [baseball.asir.dev](https://baseball.asir.dev).

## Pages

- **Home**: the Yankees at a glance, hitting and pitching leaders, standings.
- **Standings**: by division (with each season's alignment from 1969), by league before.
- **Players**: hitting or pitching leaderboards for one season or any span, in six views
  (standard, advanced, value, batted ball, plate discipline, Statcast), with team, league
  and position filters and the qualified rule.
- **Teams**: FanGraphs' team totals in the same six views, with records.
- **Player** and **team** pages: career tables with the majors' leaders in bold, per-club
  lines for traded players, a WAR-by-season chart, rosters, franchise history. A player's page
  carries a Hall of Fame marker and what he won (World Series, MVP, Cy Young, All-Star, Gold Glove
  and the rest, with the years), and ends with his salary by season, his current contract and his
  transactions (drafts, trades, signings, releases; injured-list moves and options on request).
- **Compare**: up to four players side by side over any span, a bar under every number (around a zero mark in the middle on a row with a negative, such as base running or fielding runs), career honors under the stats, careers by age, and a Share button that makes the board an image.
- **Charts**: laid out like a Stathead finder (the search in a sentence, Statistical / Team / Biographical
  filter sections, a sortable results table). Any stat against any other (about 950 to pick from) for teams or players, in a
  season or a span; season-by-season points and trajectories, era-adjusted percentiles,
  trend line with r², a rotatable 3D mode, team logos, CSV download and shareable links. Statistical filters (stat, ≥ / ≤ / =,
  value rows) keep only the points inside a range on any stat (wRC+ against fWAR for 30+ HR), same `?f=` as the tables. A team can be highlighted on the player
  chart with the rest of the league still drawn, and Teams / Players keeps the stats on the axes.
  Old share links from the Dash site redirect here.
- **Home-screen app**: installable on phones, and pages you have opened work offline (NOTES.md,
  2026-11-11).

## Qualified

MLB's rule for rate stats: 3.1 plate appearances (hitters) or 1 inning (pitchers) per team
game, rounded to the nearest whole number (502 PA and 162 IP over 162 games). Counting stats
have no minimum. Over several seasons: FanGraphs' 1,000 PA or 300 IP, capped at the sum of
the season minimums. Checked against FanGraphs' own qualified lists for every season
1871-2026: identical in 142 of 156 hitting seasons and 153 of 156 pitching seasons, 18
player-seasons different in all (FanGraphs edge cases with traded players).

Each rate stat takes the qualifier of the site it comes from (`web/queries.py`: `RULES`, `rule_of`). The
Baseball Savant stats use Savant's own, lower bar: 2.1 PA (hitters) or 1.25 batters faced (pitchers) per
team game, counted against the schedule (162, 60 in 2020) and rounded up. Checked against Savant's
percentile-rank qualified lists for 2015-2025: 2,746 hitter-seasons and 3,937 pitcher-seasons, no
differences. Tables list a player who meets the bar of any rate stat shown and grey out the others; a
chart dot needs the bar of every rate stat on its axes.

## Data

`pipeline/` fetches FanGraphs leaderboards into season CSVs (`all_batting_stats/`,
`all_pitching_stats/`, `team_batting/`, `team_pitching/`, plus per-club lines for traded
players in the data volume) and builds `baseball.sqlite`: a column store with one
compressed float32 array per season and stat, careers precomputed, and a catalog of what
each stat is (name, group, format, direction, counting or rate).

```bash
python -m pipeline.fetch --csv-root . --stints-root data/stints --start 2026 --end 2026
python -m pipeline.build --csv-root . --stints-root data/stints --output data
DATA_ROOT=data flask --app app run
```

The updater (`python -m pipeline.updater`) refreshes the season in progress hourly
(FanGraphs' live split), checks daily in the off-season, refetches every season once a
month for FanGraphs' recalculations, and rebuilds the database when anything changed.

Awards and the Hall of Fame (`pipeline/honors.py`, once a week) are kept beside the database
in `honors.json`: award recipients from MLB's Stats API, joined on the MLB player id, and
Hall of Fame members with what each was inducted as from Baseball-Reference's list.

Salaries, contracts and transactions (`pipeline/ledger.py`, once a week) are kept beside the
database in `ledger.sqlite` (written by `pipeline/ledgerdb.py`, read by `web/ledger.py`), with
what was fetched in `ledger/`:

| What | Source | Asked for |
| --- | --- | --- |
| Salary by season | the `salary` column of Baseball-Reference's daily WAR files | never: `pipeline/bwar.py` already has them |
| Transactions through 2009 | Retrosheet's transaction file, ids matched with the Chadwick Bureau register | once (`ledger/retrosheet.json.gz`) |
| Transactions from 2010 | MLB Stats API `/transactions`, a month at a time, and `/draft/<year>` | a month until three weeks after it ended |
| Current contracts | FanGraphs RosterResource payroll pages, one per club | 30 pages a week; the previous contracts stay if one fails |

Retrosheet asks for this notice wherever its data is used, and the site carries it on the About
page and under every transaction list: "The information used here was obtained free of charge
from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at
www.retrosheet.org."

## Deploy

```bash
cd ~/vps-infra/stacks/baseball-dashboard
docker compose build && docker compose up -d --wait
```

Two containers from one image: `baseball-dashboard` (gunicorn, read-only data) and
`baseball-updater`. The Dash site is in `legacy/dash/` with a rollback compose file.

## Tests

`python -m pytest tests -q` builds a database from the 1955 and 2024 fixtures in
`tests/fixtures/` (real FanGraphs data, gzipped) and checks the build, the qualified rule
against FanGraphs' lists, spans, every page, the chart API and old-link redirects.
