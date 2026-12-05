# Notes

## 2026-11-11: Dash site replaced

The Dash/Plotly scatter explorer (tag `dash-final-baseball`, code in `legacy/dash/`) was
replaced by a Flask site built like the basketball site (basketball.asir.dev): the same
dark theme, orange accent and Geist font, server-rendered tables and pages, an SVG chart
explorer, and a pipeline that builds one SQLite file.

- **Kept from the Dash site:** the FanGraphs data and fetch parameters, team identity
  recoding (shared codes like MIL split by teamid), name eras, league eras, colors, the
  dated logos (`Logos/eras/manifest.json`), counting-stat list, span rules (counts add;
  AVG/OBP/SLG/ERA/WHIP/K%/BB% rebuilt from totals; other rates weighted), FanGraphs'
  multi-season qualified cut, and every chart feature: season ranges, season-by-season
  points, trajectories, era-adjusted percentiles, trend line, composite-rank coloring,
  mean lines, 3D (now a dependency-free rotatable SVG), logos, CSV export, shareable links.
  Old share links (`/?view=...&x_stat=...`) redirect to `/chart` with the same settings.
- **New:** home page (Yankees card, leaders, standings), standings by division with
  each season's alignment, players and teams tables in six views for any span, player
  pages (career table, majors' leaders in bold, qualified marks, per-club lines for traded
  players, WAR by season), team pages (summary with ranks, rosters including traded
  players, franchise history), compare, search.
- **Traded players:** FanGraphs' normal leaderboards give one combined row ("- - -").
  The split-teams view (`team=0,to`) is fetched too, keeping only players with more than
  one club, so rosters and player pages show each stint. Backfilled 1871-2026.
- **Qualified:** single season `round(3.1 x TG)` PA or `TG` IP, where TG is FanGraphs'
  team games for the player. Rounding half up matches FanGraphs best (142/156 hitting
  seasons identical vs 118 for an exact `PA >= 3.1 x TG` and 123 for rounding down; 502 PA
  at 162 games always qualifies on FanGraphs). Rates need it; counts never do (tables
  list qualified players in Qualified mode because every view has rate columns; the chart
  applies it when either axis is a rate; home leader boards per stat).
- **Data no longer refreshed:** `qualified_batting_stats/` and `qualified_pitching_stats/`
  (the new site derives qualified players). They stay on disk for the rollback image.
- **Storage:** `baseball.sqlite` is a column store (one zlib float32 array per kind,
  season and stat), about 100 MB for 1871-2026, so a page reads only its columns. Careers
  are precomputed as season 0. Float32 is enough for display; sums run in float64.

Rollback:

```bash
docker rm -f baseball-updater baseball-dashboard
docker compose -p baseball-dashboard -f legacy/dash/docker-compose.rollback.yml up -d
```

Leftover images to remove by hand when convenient (the agent cannot run `docker rmi`):
the many `baseball-dashboard-baseball-dashboard:*` tags from earlier Dash work,
`baseball-site-base:dev`, `baseball-site:candidate`.

## Follow-ups from the logo chat (2026-11-11)

The Dash-era session (`20261110_213200_37868ebc`) left three open suggestions for
clubs with no logo (code squares) and several Dash features; all are in the Flask site:

- **Names and leagues by season** for 1871-1900, the Federal League and the Negro
  Leagues: `pipeline/historic_teams.json` (Lahman `Teams.csv` matched on W-L-R for
  431 team-seasons; Seamheads team pages for 344 Negro League team-seasons; AC from
  Wikipedia). `teams.team_name`/`league_name` use it; standings group by the real
  league (Players' League, Eastern Colored League, ...). Hover shows "CPI · Players' League".
  How to rebuild: `tools/team_names/README.md`.
- **Colors**: `pipeline/historic_colors.json`, only colors stated in Wikipedia
  infoboxes (27 clubs). Code squares and table chips use them.
- **Logos**: 15 Negro and Federal League logos from Wikipedia/Commons, each checked by
  eye; provenance and licenses in `Logos/eras/historic_sources.json`, script
  `tools/logo_eras/historic.py`. 707 code-square team-seasons became 595.
- **Min PA/IP**: FanGraphs' 62-option ladder for seasons and spans, plus "Other
  number..." for any value; hint line under the filters.
- **Player pages**: percentile ranks (Savant-style, vs that season's qualified players,
  default = latest qualified season) and a career facts line.
- **CSV export** rounds to the displayed precision.
- **Bug fixed**: spans entirely before 1954 lost OBP/OPS/BABIP (no SF recorded); missing
  SF/HBP now count as 0, as on FanGraphs (Ruth .474/.690/1.164).
- `SCHEMA_VERSION = 2` (team_seasons.lg_name): the updater rebuilds the DB on start.

## Era percentiles fixed; fWAR and bWAR (2026-11-11)

- **Era-adjusted percentiles** were mathematically right (single seasons match a hand
  calculation from the raw FanGraphs file; spans are the PA/IP-weighted mean of season
  percentiles) but had a pool bug: the team, position and league filters shrank the pool
  (Judge 2024 OPS 99.6 -> 90.0 with Yankees selected). The pool is now every qualified
  player that season in the player's league group, whatever the filters show.
- **League groups** (`teams.league_group`): AL and NL together ("MLB"), every other league
  on its own (NA, AA, UA, PL, FL, each Negro League). Before, 1920-48 pools mixed AL/NL with
  Negro Leagues clubs (65 of 170 qualified hitters in 1932). Same rule for teams and the
  player-page percentile panel. A traded player counts where he had the most PA/IP.
- The chart's "Best on both axes" used to re-rank the visible points; in era mode it now
  uses the season percentiles.
- **fWAR / bWAR**: FanGraphs' WAR keeps the key `WAR` (links unchanged) but is labelled
  fWAR everywhere (`catalog.HEADS`). bWAR comes from Baseball-Reference's daily WAR files
  (`pipeline/bwar.py`, stored gzipped in `/data/bwar`, fetched once a day with
  If-Modified-Since). Joined by MLBAM id, else name + season (+ club) for Negro Leagues
  players; stints by club, else nearest PA/IP. Coverage 99.4-100% of player-seasons, 96% in
  1920-48. Career bWAR equals Baseball-Reference's totals (Ruth 182.6, Bonds 162.8).
  No team bWAR. Build peak memory 457 MB (was 275). `SCHEMA_VERSION = 3`.

## Chart zoom and touch; player spans (2026-11-11)

- Touch: the chart SVG is `touch-action: none` and `user-select: none`. Before, a touch drag
  scrolled the page (cancelling the 3D rotate) and a long press selected the SVG text, which
  showed as big blue blocks on iPad and could leave the page stuck in selection mode.
- Zoom (2D): drag a box (or Pan mode), pinch, Ctrl/trackpad-pinch wheel, +/- buttons; double-tap
  or Reset shows everything. Points outside the window are not drawn; ticks follow the window.
  New data resets the zoom. 3D: pinch/+/- zoom, and tick values along the three labelled edges.
- `ticks()` returns nothing for an empty or non-finite range (it could loop forever).
- Player pages: tap one season and then another (`?from=&to=`) for a span row in each table
  (`queries.player_span`) and a span option in the percentile panel. Career and span
  percentiles rank his line against everyone's line over the same seasons (FanGraphs'
  multi-season cut, same league group), via `queries.percentiles(pid, kind, lo, hi)`.
- The season number no longer links to that season's leaderboard (it picks the span).
- Photo is 2:3 like MLB's headshots (88x132; phones 64x96). The summary line always has G.

## Standout labels; ERA- on the hitting vs pitching chart (2026-11-11)

- Labels ("Standouts"): `standoutOrder()` in `chart.js` takes candidates in turn from seven lists:
  best on both axes, the loneliest dot on screen (distance to the second-nearest dot), each axis
  leader, furthest above and below the trend, and furthest from the middle. It works in robust
  z-scores of the screen position, so a far outlier counts as far (percentile ranks squash the
  tails). The old rule weighted distance toward the good corner, so labels were mostly
  good-at-both players. Labels are placed down that list until enough fit. 3D labels take the
  best overall and each axis leader in turn. basketball.asir.dev uses the same function.
- Team chart default and the "Offense vs pitching" preset use ERA- instead of ERA. ERA- is park-
  and league-adjusted with 100 as average, like wRC+. FIP- was rejected because FanGraphs has
  no FIP- for Negro League clubs (16 of 32 teams in 1925); ERA- covers every team-season.
- Stat descriptions now come from `pipeline/catalog.NAMES` at run time when present, so wording
  fixes show without a rebuild.
- Rollback image `baseball-site:pre-labels-20261111`.

## ERA+ from Baseball-Reference; accented names; surname fallback (2026-11-11)

- ERA+ is Baseball-Reference's stat; FanGraphs does not publish it. Its parts are in the
  war_daily_pitch file we already fetch for bWAR: `ER_lg` (earned runs a park- and
  league-average pitcher allows in the same innings) and `ERA_plus`. ER = 100 * ER_lg / ERA+
  (a blank ERA+ is a stint with 0 ER). Hidden columns `ERlg` and `bER` (INTERNAL) are stored on
  pitcher season, stint and career rows; ERA+ = 100 * sum(ERlg) / sum(bER) for any span or
  career, as Baseball-Reference computes careers. Checked against Baseball-Reference: Rivera
  career 205, Pedro 154, Walter Johnson 147, Grove 148, Skubal career 138; Pedro 2000 291,
  Gibson 1968 258, Maddux 1994 271 and 1995 260, Gooden 1985 229, Skubal 2024 174. BR's ER
  equals FanGraphs ER for every pitcher in 1955, 1999 and 2024 (half of 1873 differs).
- Team ERA+ adds up the team's pitchers (one-club pitchers from season rows, traded ones from
  their per-club rows); blank when matched pitchers threw under 95% of the team's innings.
  Coverage 3,437 of 3,480 team-seasons (all of 1949+; 774 of 809 in 1920-48).
- Team chart default and "Offense vs pitching" now use ERA+ (higher is better, like wRC+).
  ERA+ is in pitcher Standard and Advanced tables, the leaders boards and the percentile panel.
- BR's files encode accented names twice ("GÃ³mez"); `bwar.fix_text` repairs them (9,893 rows).
- Name fallback for players without an MLBAM id whose full name does not match: the only
  player with his surname on that club that season, and only if PA (IP) agree within 35% (or 3).
  Catches "(Unknown) Latimer"/"Latimer", "Lewis"/"Lucius Hampton". Without the PA check it took
  namesakes (a 4-PA "(Unknown) Day" matched a 287-PA player).
- Players with bWAR: 23,590 of 23,767 (was 23,118). Schema 4; new code also serves a schema-3
  database (checked), so the 2-minute rebuild after deploy is safe. Rollback: tag
  `baseball-site:pre-eraplus-20261111` as `baseball-site:latest` and `docker compose up -d`; its
  updater sees schema 4 and rebuilds the database to schema 3 by itself.

## Average lines on 3D charts (2026-11-11)

- The 3D view ignored "Average lines" (never implemented). Now each axis's average is a plane
  through the cube: dashed outline, faint fill, "avg <stat> <value>" at the middle of its
  outermost edge that is clear of other text. Rotates with the cube.
- Also ignored in 3D before: Plain color (now plain), and Trend line, Team logos and
  Trajectories, which are now greyed out in 3D with the note "2D charts only".
- 3D text no longer collides: tick values, axis titles and average labels reserve space; names
  go right, left, above or below their dot and never cover another named dot; text is kept
  inside the chart (phones were cutting off axis titles). The cube is a bit smaller on phones.

## Baseball Savant stats and league-average rows (2026-11-11)

- Source: Savant's custom leaderboard CSV (`pipeline/savant.py`), one file per season and type,
  2015 on, min=0 (every player), joined to FanGraphs players by MLBAM id. The updater fetches the
  current season once a day and every season once a month (24 files, ~35 s). Files live in
  `/data/savant`; a failed download keeps the old files and never stops the FanGraphs refresh.
- New stats: Sweet-Spot%, xwOBAcon, Sprint (hitters), pitchers' xAVG/xSLG/xwOBA, Barrel/PA
  (from FanGraphs' Barrels), and a "Savant discipline" table: Zone%, Z-Swing%, Z-Contact%,
  Chase%, Chase contact, Edge%, Swing%, Whiff%, Meatball%, Meatball swing%. Savant's Zone% and
  Chase% use Statcast's zone; FanGraphs' Zone% and O-Swing% (BIS zone) stay in Plate discipline,
  so the Savant ones are stored as `svZone%`, `svZ-Swing%`, ... and shown as Zone%, Z-Swing%.
- Each rate is stored with its counts (hidden `sv*` columns: pitches in/out of zone, swings,
  contact, whiffs, batted balls, ...) and rebuilt from summed counts for spans and careers.
  Checked: Judge 2026 matches his Savant page on all 16 stats; Judge career (2016-2026) matches
  Savant's "Player" row on all 14 checked (Zone 45.2, Chase 22.3, Whiff 33.4, xwOBA .436, ...).
- League rows: kinds `lbat`/`lpit`, one row per season per league group ("MLB" = AL+NL, plus
  "AL", "NL", and each other league), built by adding up FanGraphs' team rows (so a rate is the
  league's own) and, for MLB 2015+, every Savant player's counts. Index stats (wRC+, ERA+, ERA-,
  ...) are 100. Counting stats are left blank. 1927 MLB: .284/.345/.393.
- Savant's own "MLB" row on a player page is the league pooled over 2015 to now (checked against
  Judge's page: 14 of 15 stats within rounding), whatever seasons the player played. Here, the
  league row under Career is the league over his seasons in his league group, the span row's is
  over the span, and "League average under every season" (saved per device) adds one under each
  season. Leaderboards pin the league line for the seasons shown (AL or NL when picked).
- Percentile panel: Chase% and Whiff% replace O-Swing% and Contact% (hitters) and SwStr% and
  O-Swing% (pitchers), and Sweet-Spot%, Sprint and pitchers' xwOBA are added, when every season
  ranked is 2015 or later; earlier seasons keep the FanGraphs stats.
- Team tables have no Savant stats (Savant does not split a traded player's season by club), so
  the Savant mode is not offered there and empty columns are dropped.
- Sorting a player table keeps each season's club and league rows under it (class `child`).
- Schema 5. New code serves a schema-4 database (checked: player, board, team, chart pages all
  200), so the rebuild after deploy is safe. Build: ~102 s, peak 499 MB (updater limit 768 MB).
  Rollback: tag `baseball-site:pre-savant-20261111` as `baseball-site:latest`, `docker compose up -d`.

## Searchable stat pickers on the chart (2026-11-11)

- The Flask rewrite replaced the Dash explorer's searchable, clearable dropdowns with native
  selects: no "x" to drop the Depth stat, and no typing to find a stat (iPad shows a scroll wheel).
- `web/static/statpick.js` (same file on both sites) puts a button over each `<select
  data-statpick>`: tap opens a panel with a focused "Type to search stats" box over the grouped
  list; typing filters by abbreviation, key, full name and group (every word must match; exact
  and prefix matches first); arrows and Enter, or tap a row. `data-clear` adds an "x" that picks
  the "" option in one tap. The select stays in the page, hidden, and keeps the value; setting
  `.value` from code or rebuilding the options re-renders the button, so chart.js is unchanged.
- The search box is 16px so iOS does not zoom when it focuses; the list refits when the on-screen
  keyboard resizes the visual viewport. Checked with simulated touch in Chromium at iPad and
  phone sizes, not on a real iPad.

## Retired players open on Career; stats that start mid-career are labelled (2026-11-11)

- The percentile panel opened on a player's latest qualified season, so a retired player showed his
  last, usually worst, year (Alomar: 2003, wRC+ 81, 10th percentile). Now a player whose last season
  is before the latest season in the data opens on Career; active players still open on their
  latest qualified season, and a span or an explicit `pseason` still wins.
- Stats whose data starts after a player's first season (FanGraphs plate discipline and batted
  balls 2002, Statcast and Savant 2015, bat speed 2023, WPA 1974, pitchers' K%/BB% 1916; the first
  season is `MIN(season)` in `cols`, which holds only seasons with data) cover the later seasons
  only. Career and span percentiles rank those stats over those seasons, against everyone's line
  qualified over the same seasons (Alomar's O-Swing%: his 2002-04 against the 243 hitters qualified
  over 2002-04; before, against the 792 qualified over 1988-2004), with "2002-04 only" under the
  stat and a note giving the pool. Career and span rows mark those cells with a dagger and a
  footnote under the table, and the league row under Career fills them over the same seasons
  (it was blank, because the league line dropped stats missing from its first seasons).

## Team bWAR (2026-11-11)

- The teams table had an empty bWAR column (hidden since the Savant change, which drops empty
  team columns). Team bWAR is now the sum of the club's players' bWAR, one-club players from season
  rows and traded players from their per-club rows, which is how Baseball-Reference totals a team.
  Checked against BR's daily files summed by club: 2024 hitting 589.9 and pitching 409.9 both equal
  BR, every club; all 2,021 team-seasons since 1947 within 0.22 (hitting) and 0.12 (pitching).
- Blank when matched players cover under 95% of the club's PA (IP): 73 of 6,960 team-seasons, all
  Negro League clubs except 1875 BKA and WSO and 1884 St. Paul. Over a span a club with any blank
  season has a blank total (`queries.team_gaps`, keyed like `db.table` by franchise id), on the
  table and the team chart, so a franchise total never silently leaves a season out.
- Matching: `BWar.clubs()` pairs each season's FanGraphs club codes with BR's from players matched
  by MLB id (1890s Chicago CHI = BR CHC, CL87 = CLE), so the same-club checks work; and a fallback on
  BR's player-id stem (`stem("George Pearce") == "pearcge"`, BR's pearcge01 "George Pierce"), only
  for a unique player on that club with agreeing PA/IP. 82 player-seasons gained bWAR, none lost or
  changed; players with career bWAR 23,590 -> 23,627. All 82 pairings checked (renamed players such
  as Bill Banks = BR banksbi01 "Bill Yerrick"; Willie Wells Jr. = BR wellswi01, Memphis 1945-46).
- Schema 6 (rebuild after deploy). New code serves a schema-5 database: the column is simply absent.

## Pinned name column when a table scrolls sideways (2026-11-11)

- Bug (iPad, teams table over a span): highlighted rows (favourite team, and on basketball the
  picked/span seasons) tinted their sticky name cell with a translucent colour, so the columns
  scrolling under it showed through; and only body cells were sticky, so the header cell above the
  names scrolled away and the headings slid out of line.
- Fix: rows set `--tint` (and `--base` where their cells are not on the plain surface: total rows
  raised, group rows bg); a sticky `td.name`/`th.name` paints the tint over that solid base. app.js
  marks the header cell above a pinned column `name`, so it is pinned too. Checked at iPad portrait
  with every wide table scrolled 420px: header pinned and aligned, no translucent pinned cell.

## AL / NL filters count only play in that league (2026-11-11)

- Bugs: the AL/NL filter took a span line's league from its last season, so all-time NL batting was
  led by Babe Ruth (whole career; last season the 1935 Braves), Aaron and Hornsby were AL, and the
  Brewers' 1969-97 AL seasons counted under NL. And every traded player ("- - -") passed both
  filters, so 1943 NL pitchers included Satchel Paige and Bill Byrd (two Negro League clubs).
- Now `db.table(kind, lo, hi, stats, league)` builds each season from that league's play
  (`db._league_season`): clubs in it (`teams.in_league`, also divisions), one-club players there, a
  traded player's season line if all his clubs were there, else his per-club rows with its clubs added
  up (TG = his largest club's games, so 1990 McGee qualifies in the NL on 542 PA at .335 and not in
  the AL). Team W-L (`_records`) and the bWAR gap check take the league too. MLB is unchanged.
- Checked: Brewers AL 2200-2367 (1969-97, Pilots included) + NL 2308-2287 = franchise; Astros NL
  3999-4134 + AL 1178-987; fWAR halves add to the MLB totals; Ruth NL = 1935 BSN 92 PA; fixture test:
  NL batters' PA over 1955-2024 equal NL clubs' PA within 0.2%.
- Not cached per season (one all-time query would add ~150 entries to a 400-entry cache that clears
  when full); `db.table` caches the result. A 72-page sweep: worst 3.9 s uncached, 391 MiB vs 300 MiB
  for the old image, so mem_limit 512m -> 768m.

## Home-screen app and offline use (2026-11-11)

- Installable PWA on phones and tablets: `/manifest.webmanifest` and `/sw.js` come from
  `web/pwa.py`; icons in `web/static/icons/` are rendered from `favicon.svg` by
  `tools/make_icons.py` (rounded tile, maskable full-bleed, 180 px apple-touch-icon).
  The manifest link has `crossorigin="use-credentials"` because a manifest is otherwise
  fetched without cookies, which matters behind a sign-in gateway.
- `web/sw.js` (same file on basketball and baseball; `/sw.js` prepends a CONFIG line with
  this deploy's versioned static files, so every deploy updates phones by itself):
  - Pages: network first, every page that loads is saved (newest 300). With no connection,
    no answer within 8 s, or a 5xx during a restart, the saved copy is served with
    `data-saved` on `<html>` and app.js shows "Offline: saved copy from ...". A page never
    opened shows a grouped list of saved pages instead.
  - The main pages (nav pages plus the favourite team) are refreshed at most hourly while a
    page is open online (app.js posts "warm"), so they are recent when the signal drops.
  - Static files cache first, all stored on install; old versions dropped on activate, with
    an ignoreSearch fallback for pages saved under an older version.
  - Images cache first (newest 800); MLB headshots are fetched with CORS (img.mlbstatic.com
    sends `Access-Control-Allow-Origin: *`) so they are not padded opaque entries.
  - `/api/chart`: network first, saved copy offline. `/api/search` offline searches the
    titles of saved player and team pages ("Saved for offline").
  - Sign-in redirects (`/oauth2/`, opaque redirects) pass through and are never saved.
- Installed app only: returning after 15+ minutes reloads the page when online.
- Checked in Google Chrome at Pixel 7 size against a container of the new image: no
  installability errors (persistent profile), all main pages and static files saved, saved
  copies styled with the banner both with emulated offline and with the server stopped,
  list page for unsaved pages, offline search, banner gone back online, no console errors.
  On production https://baseball.asir.dev the same checks passed (server not stopped).
  Basketball and usage are behind Pocket ID, so production there was checked only through the
  container IP; a real phone install was not tested. iOS keeps a home-screen app's cookies
  apart from Safari's, so the installed app asks for the passkey once.
- Rollback image: `baseball-site:pre-pwa-20261111` (retag as baseball-site:latest and `docker compose up -d --no-build baseball-dashboard`).

## Site mark redrawn (2026-11-11)

- The old mark (a circle with two plain curves) read as a tennis ball. New mark: the same
  circle and line weight as basketball's, seams as circular arcs, 4 square-ended stitches per
  seam, tilted 45 degrees. `tools/make_mark.py` prints the favicon and the header `<svg>`;
  `tools/make_icons.py` renders the app icons from the favicon.
- Chosen from ~20 variants rendered at 16, 32, 64 and 160 px beside the basketball mark: short
  round-capped stitches looked like beads, V-chains like wheat, slanted ones like cracks.
- Rollback image: `baseball-site:pre-logo-20261111`.

## Team G and the teams table's average wRC+ (2026-11-12)

- G on team lines was FanGraphs' team G, which adds up its players' games: the Giants showed
  272,253 all-time and a 2026 club about 2,400. `db._season_table` now gives team kinds TG (the
  club's games, ties included: 1908 Giants 98-56 in 157), so tables, spans and charts agree.
- The teams table's league row showed wRC+ 100 (FanGraphs' league line is 100 by definition, scaled
  to non-pitchers) while every NL franchise was 88-98: team lines include pitchers' hitting. PA-
  weighted, NL clubs averaged 94 before the universal DH (2019: 94; 1973-2021: 93.5), AL clubs 99.6
  after 1973, both about 93 before. `queries.team_league_row` now shows the average club's index
  stats (PA or IP weighted, AL and NL clubs only); player tables keep 100. All-time: NL 94, AL 97,
  MLB 95; 2026 NL 100. A footnote under batting team tables says why.
- Rollback image: `baseball-site:pre-teamg-20261112`.

## Chart: Qualified always means qualified (2026-11-12)

- Bug (Asir, iPad): Players, hitters, 2000-2026 season by season, bWAR vs fWAR, Min PA Qualified said
  "That is 24,168 points". The chart applied the qualified rule only when an axis was a rate stat,
  so two counts (bWAR, fWAR; HR, SB) meant no minimum: every hitter-season, pitchers batting too.
- Now "Qualified" on the chart is the batting- or ERA-title playing time whatever the stats, as the
  players table and FanGraphs use it; a number from the ladder (down to 1) still shows everyone.
  Same query: 3,961 points, 129-166 a season (2020: 142), led by Bonds 2002/2001/2004; combined
  span (1,000 PA): 1,298. Pitchers SV vs SO 2026: 46 qualified, 858 at 1 IP.
- Rollback image: `baseball-site:pre-chartq-20261112`.

## OPS+ from Baseball-Reference; traded players' per-club bWAR fixed (2026-11-17)

- OPS+ is Baseball-Reference's park- and league-adjusted OPS; FanGraphs does not publish it. The
  war_daily_bat file we already fetch has its league side per stint: `TOB_lg` and `TB_lg`, the times
  on base and total bases a park- and league-average hitter would reach in the same PA and AB. OPS+ =
  100 * (OBP / lgOBP + SLG / lgSLG - 1) = 100 * (TOB / TOB_lg + TB / TB_lg - 1). Hidden columns on
  hitter season, per-club and career rows: `TOBlg`, `TBlg` (BR) and `bTOB`, `bTB` (FanGraphs' H + BB +
  HBP and total bases, kept only where the league side matched), so any span is 100 * (sum bTOB / sum
  TOBlg + sum bTB / sum TBlg - 1), Baseball-Reference's career method (`aggregate.rebuild_rates`).
- Checked against Baseball-Reference pages (2026-11-17): careers Ruth 206, Williams 191, Bonds 182,
  Gehrig 179, Hornsby 175, Mantle 172, Cobb 168, Trout 166, Aaron 155, Mays 155, Pujols 145, Judge
  176, A-Rod 140, Jeter 115 (14 of 14); 2026 Judge 140, Trout 131. Against BR's published OPS+ for
  every one-club AL/NL season with 100+ PA (n = 38,435): 99.5% within 1, 99.99% of seasons since 1990 to
  0.01; the misses are 1880s-90s lines where the counts differ (1889 Chicago up to 16).
- Only where FanGraphs and BR agree on the line's PA within max(3, 10%) (`build.PA_SLACK`; BR's PA
  rides along as `brPA` and is never stored). FanGraphs files Harry Moore (1884 WST, 480 PA) under
  Sparrow Morton's MLB id (8 PA): OPS+ 14,652 without the check. Calibrated on all 100+ PA lines: AL/NL
  lines 5-10% apart still match BR (bookkeeping outside OBP and SLG), Negro Leagues lines 3-5% apart
  are already ~8 points off (the two sources record different lines). Coverage: 45,639 of 46,157
  seasons with 100+ PA; 99.7-100% per decade except 1920-48 (93-95%).
- BR rows with no WAR stay out, as before. Letting in the 60 that batted moved six Negro Leagues
  players' bWAR through new name collisions (Johnny Taylor 6.8 -> 6.9); they get no OPS+.
- Team OPS+ adds up the club's hitters (one-club from season rows, traded from per-club rows), blank
  under 95% of the club's PA: 3,288 of 3,480 team-seasons. 2024 NYY 115, LAD 120, SEA 102, CHW 76
  equal BR's team pages. League rows are 100.
- Shown in hitter Standard and Advanced tables, the leaders boards, the percentile Value group,
  Compare, and a chart preset "OPS+ vs wRC+" (2026 qualified: 135 hitters, r = 0.987).
- Bug fixed, found while checking OPS+ per club: `BWar.clubs()` learned the FanGraphs -> BR club
  code pairing from the per-club file too, where every player had several clubs, so the only votes
  were odd lines (2022: NYY -> KCR, KCR -> ARI) and real stints swapped. Live since bWAR was added:
  Benintendi 2022 showed KCR 0.55 / NYY 2.30 (BR: 2.30 / 0.55); also Iglesias 2013, Leonys Martin
  2018, Crisp 2016, Smoak 2010, Kazmir 2015. `season_columns` now keeps each season's map and
  `stint_columns` reuses it. 294 per-club lines changed: 155 now equal BR's same-club stint, 139
  pitchers' 0.0 lines moved to the club BR lists, none worse (per-club bWAR = BR same-club stint:
  13,328 of 13,329, was 13,173). Team bWAR changed in 35 team-seasons, all now equal BR's club sums
  (2022 KCR 9.89 -> 11.65, NYY 37.37 -> 35.62; 2013 BOS/DET, 2018 CLE/DET); worst gap since 1950
  1.76 -> 0.22. Season and career bWAR, every FanGraphs column, rows and players are byte-identical
  to the previous database.
- Schema 7. Build ~107 s, peak 569 MB (updater limit 768 MB). New code serves a schema-6 database
  (20 page types return 200, OPS+ simply absent), so the rebuild after deploy is safe.
- Also deployed with this: ad3cb58 (service worker /oauth2/ navigation fix, committed 11-16).
- Rollback: tag `baseball-site:pre-opsplus-20261117` as `baseball-site:latest`, `docker compose up -d`;
  its updater sees schema 7 and rebuilds to schema 6.

## Full offline copy (2026-11-22)

Asir asked for both sports sites to work fully offline. Saving pages cannot do that
(27,000 player and team pages before any tab, filter, span, compare or chart), so a
device keeps the database and runs the site's own code on it.

- What a device holds: `baseball.sqlite` (111 MB), this repo's `app.py`, `web/` and
  `pipeline/` (app.zip), the logos, Pyodide 314.0.8 (Python 3.14 as WebAssembly) with
  numpy, Flask and its dependencies (18 MB), and this season's 1,472 player photos (23 MB).
  Measured in Chromium, Firefox and WebKit: 162 to 166 MB on the device, a 115 MB
  download plus the photos.
- Server, `web/offline.py` (same file on basketball): `/offline/manifest.json`,
  `/offline/chunk/<sha256>`, `/offline/rt/<version>/<file>`. Every file is cut into
  256 KB pieces named by SHA-256, gzipped when that is smaller. A device downloads the
  pieces it lacks, so an interrupted download resumes and a refresh costs only the
  pieces that changed. The pieces are built under `OFFLINE_ROOT` (default
  `/tmp/offline-pack/<site>` in the container, about 90 MB) by a separate small process
  the manifest route starts when the database or code changed (about 15 s). The runtime is
  fetched into `web/offline_rt/` when the image is built (`python web/offline.py
  fetch-runtime`, every file pinned by SHA-256); it is not in git.
- Access: the site is public, so the copy is offered only to a device holding
  `OFFLINE_KEY` (in `.env` beside docker-compose.yml, not in git; sent as `X-Offline-Key`).
  Without the variable the three routes answer 404 and About shows no card. A device gets
  the key once from `https://baseball.asir.dev/about?offline_key=<key>` (kept in
  localStorage, removed from the address). Other visitors see one quiet "Offline copy"
  line on About; opening it gives a key field, which is how an installed home-screen app
  (no address bar) is unlocked. If the key is changed, the card on a device with the old
  one asks for the new one.
- Device, `web/static/offline/` (same files on basketball):
  - `ui.js`: the "Offline copy" card on About (Download, Pause, Update, Remove) and a check
    on every other page at most every 20 minutes. An update under 40 MB, or any update on a
    connection the browser reports as Wi-Fi, downloads by itself; a larger one waits for a tap.
  - `sync.js` (worker): downloads and verifies pieces into the browser's private file system
    (`offline/chunks/<sha256>`), Pyodide into a cache, then the photos into the `photos-v1`
    cache. When the pieces are complete it records the manifest in the `meta-v1` cache;
    that record is what "this device has a copy" means. Old pieces are deleted afterwards.
  - `engine.js` (module worker): starts Pyodide, mounts the pieces as read-only files under
    `/data` (read on demand, 48 MB kept in memory), unpacks the code into `/app`, calls
    `create_app()` and answers requests through Flask's test client.
  - `shell.js`: the page shown with no connection. It starts the engine once and runs the
    site in a full-size frame; the window's address and title follow the frame.
- `web/sw.js`: with a copy on the device and no connection (or no answer in 5 s, or a
  5xx), a page opens in the shell; pages, `/api/search`, `/api/chart` and logos requested
  inside it are rendered by the engine and marked `data-local` ("Offline copy: data as of
  ..."). A page the server sent after it last confirmed the copy as current is still
  preferred, since it may be newer. Online, pages come from the server as before.
  Without a copy nothing changes: saved pages and the offline list.
- Firefox: navigation preload is now off there. With it on, an unreachable server gave
  "Problem loading page" instead of the saved page (the failed preload fails the
  navigation), so offline use on Firefox for Android did not work with a poor connection.
  Chrome and Safari keep preload.
- Safari books 1 MB against the site's storage allowance for every file written through
  a sync access handle until the next launch (501 MB shown for 138 MB). `sync.js` writes
  with `createWritable()` where it exists (162 MB shown) and falls back to the handle.
  A private window in Safari has no file storage; the card says so.
- Updates: the updater rebuilds the whole database once a day even in November, but the
  build is repeatable. A rebuild from the same files differed from production's in 1 of
  424 pieces (the build time), and one with 40 players' 2026 WAR and Offense changed
  differed in 7 (1.1 MB to download). So a daily refresh costs a device about 1 MB.
- Speed, measured on this server: first page with no connection 8 to 17 s (Python starting),
  then 0.1 to 2.6 s per page. The all-time career table takes about 6 s.
- Stays online only: nothing on this site. A photo of a player who did not play this
  season shows only if it was seen before.
- Tests: `tests/test_offline.py` (pieces rebuild every file byte for byte, the key, the
  code bundle holds no secrets, and the engine's pages equal the server's byte for byte
  through `tests/test_offline.mjs` under Node), `tests/test_sw.js` (the worker's routing).
  `tools/offline_browser.py <url> --key K --browser chromium|firefox|webkit` downloads the
  copy in a real browser, cuts the connection with a relay it controls and uses the site:
  31 of 31 checks in each of the three browsers. Not tested on the real phone or iPad.
- Live since 2026-11-22 18:52 UTC (commit bc167f6). On https://baseball.asir.dev in Chromium
  and on the production container in Firefox and WebKit the browser check passed 29 of 29.
  The quiet "Offline copy" line with the key field went live at 20:17 UTC (commit 68b67a5):
  31 of 31 on https://baseball.asir.dev in Chromium. Firefox and WebKit were not rerun on
  that build (only `ui.js` and `app.css` differ from the one they passed). The copy's
  version did not change, so a device that already had it downloaded nothing again.
- Rollback images: `baseball-site:pre-offline-20261122` (before the feature) and
  `baseball-site:offline-20261122-first` (the first deploy, without the key field). Removing `OFFLINE_KEY` from `.env`
  and recreating the container switches the feature off without a rollback.

## 2026-11-26: Find in Teams view finds a player's clubs (parity with basketball.asir.dev)

Asir's basketball report (Teams chart, "Brunson" in Find: every logo faded, no word why) applied
here too: "Judge" in the Teams view faded all 30 clubs.

- `queries.chart_find` + `/api/chart/find?q=&season=&to=`: players whose name matches (search
  index order, career WAR), with their clubs in the span as `[season, code, franchise id]` from
  `rows` (kinds bat, pit, sbat, spit; a traded season counts each club, e.g. Soto 2022 WSN and
  SDP). 23 ms on the live data.
- `chart.js`: when no club name matches, the best-known match who played in the span lights his
  clubs (one season: season and code; a span: franchise id; season by season: each team-season).
  A line under Find says what was found ("Juan Soto: WSN, SDP, NYY, NYM. Also Gregory Soto, ...:
  type more of the name.") with "Show players"; in Players view it says when no one on the
  chart matches (the minimum or a filter), or when the matches are outside the zoom.
- Test: `test_team_chart_find_lights_up_a_players_clubs`; `pytest tests -q`: 86 passed
  (`uv run --no-project --with-requirements requirements.txt --with pytest python -m pytest tests -q`).
- Checked on a candidate on the live data at 412, 450 and 1440 px: Judge lights NYY; Soto over
  2020-2026 lights WSN, SDP, NYY, NYM; season by season the eight exact team-seasons; no console
  errors or sideways scroll.
- Rollback: tag `baseball-site:pre-findnote-20261126` as `baseball-site:latest`, then
  `docker compose up -d --no-deps --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

## 2026-11-27: offline shell no longer spins for ever when its frame is sent elsewhere (parity with basketball)

Found on basketball.asir.dev (phone report): with the gateway session expired, the shell's frame
followed the sign-in redirect to id.asir.dev, which refuses frames, and the shell waited for ever
on "Starting the site...". Baseball has no gateway, but `web/sw.js` and
`web/static/offline/shell.js` are the same files on both sites, so the change is here too:
- `framed()`: a redirect for the frame while online is not followed in the frame; the frame gets
  a page that loads the address in the whole window (`leaveShell`). `page()` then waits for the
  server for 30 s instead of opening the shell again.
- `shell.js`: a frame on a page the shell cannot read reloads the window once, then says so with
  Try again instead of looping.
- Tests: `tests/test_sw.js`; `tools/shell_signin_browser.py .` (real Chromium with a fake gateway
  that refuses frames: passes here, fails on the old files). `pytest tests -q`: 86 passed.
- basketball's NOTES.md (same date) has the cause from the server logs.
- Deployed 2026-11-27 17:15:06 UTC (12:15 PM ET): `docker compose build baseball-dashboard`, then `up -d --no-deps
  --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`; the updater was left running.
  Public https://baseball.asir.dev serves the new `/sw.js` and `shell.js`.
- Rollback: `docker tag baseball-site:pre-shellfix-20261127 baseball-site:latest`, then `docker compose up -d --no-deps --no-build
  baseball-dashboard` from the same folder.
- On the public site after the deploy: `tools/offline_browser.py https://baseball.asir.dev --direct
  --key <OFFLINE_KEY> --site baseball --browser chromium`, 31 of 31. The public https address needs
  `--direct`: without it the relay speaks plain TCP to port 80 and the first reference page has no
  `main.page`. `tools/offline_browser.py` also no longer fails when About is not network-idle in 15 s
  (same file as basketball).

## 2026-11-27: stat ranges on Players and Teams (parity with basketball.asir.dev)

Asir asked for basketball's "at least / at most / between" filter here too, on both tables.
- `?f=stat:lo:hi,...` (e.g. `/players?f=HR:30:,K%25::20`, `/players?kind=pit&f=ERA::3,IP:150:`,
  `/teams?f=pct:.55:`), `web/ranges.py`. Any catalog stat for that kind (462 batting, 533
  pitching); on Teams only stats the team lines have (`_team_stats`: every stat stored for
  `tbat`/`tpit`, which leaves out Savant's per-player Chase%, Whiff%, xwOBAcon...), plus W, L, PCT.
- Values in the table's units and rounding: K% 24.3, AVG .300, ERA 3.25; IP as box scores write
  it (150.1 = 150 1/3, `ranges.innings`). Chips read "HR ≥ 30", "AVG .270–.300".
- A stat the view lacks becomes a column (and gets its league-average cell). Under Qualified a
  rate stat in a range also needs the player qualified. Switching Batting/Pitching drops the ranges
  (the same key means different things, e.g. K%). Ranges survive span, team, league, position.
- `queries.player_table` / `team_table` take `cols` and `keep`; UI is basketball's (macro
  `m.stat_ranges`, app.js block with baseball's number hints, CSS block). The picker lists every
  stat, which adds about 34 KB to the Players page (186 to 220 KB uncompressed).
- Tests: `test_stat_ranges_on_players`, `test_stat_ranges_on_teams`; `pytest tests -q`: 88 passed.
  Playwright on a candidate with the live data, batting, pitching (ERA at most) and Teams at 412 and
  1440 px: 60 of 60.

## 2026-11-27: season range menus no longer move the other year (phone report)

Asir: changing the first year of the range moved the second year too. Cause: `m.span_picker`'s
first menu set only `?season=`; with one season shown there is no `?to=`, so `_span()` took the
second year from the first (2026 to 2026, pick 2021 as first: 2021 to 2021). Picking a last year
before the first also swapped the two (`queries.span`).
- Now each menu writes both years (`.spanpick[data-lo]` in app.js): the other end stays where it
  is, and only a pick past it moves it along (first 2026 with 2015-2020 shown gives 2026 to 2026).
  Players, Teams and Compare use the macro. The chart's menus follow the same rule (they swapped
  the ends when a pick crossed).
- Checked in Chromium at 412 px: on the live site picking 2021 as the first year showed 2021 to
  2021; on the fix 2021 to 2026, then the second year changes alone, then a first year past the
  second moves it along, on all three pages and the chart. `pytest tests -q`: 88 passed.
- Deployed 2026-11-27 18:07:25 UTC (12:07 PM CT); on the public site picking 2021 now gives 2021 to 2026.
  Rollback: `docker tag baseball-site:pre-spanfix-20261127 baseball-site:latest`, then `docker compose up -d
  --no-deps --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`. Pushed (CI green on 91451d9).

## 2026-11-27: stat picker explains every column (not the code twice)

Asir: many picker entries (`pfxKN-Z pfxKN-Z`, `rBTV rBTV`, `piwFS piwFS`) repeated the acronym as their
description. 350 of 579 distinct columns had no words (`catalog.describe` fell back to the code).
- `pipeline/catalog.py`: `describe` now covers all 579. Code-pattern families are generated in
  `_family` (PITCHf/x `pfx` and Pitch Info `pi` usage, movement, velocity, arm angle, spin, pitch value; Statcast
  `sc` zones H/S/SI/SO/C/W/Z/O; Stuff+ `sp_`, PitchingBot `pb_`); one-offs are in `EXTRA` (rule violations,
  2026 ABS challenges, bat tracking, batted-ball counts). `EXTRA` outranks `NAMES`.
- Meanings are from FanGraphs' rule-violation post (2023-04-13), the Stuff+/Location+/Pitching+ primer, MLB's
  Statcast glossary (attack direction, tilt, ideal attack angle, swords) and Baseball Savant's bat-tracking page
  (competitive swings), plus the stored data: CU% = CUO% + CV%, SL% = SLO% + ST% (CV is a slurve, ST a sweeper),
  scH + scS + scC + scW = 100%, scS = scSI + scSO, rTV = rBTeamV + rFTeamV, ESV = BPTV + BTV, `aa` is arm angle
  (nonzero from 2020, submariner Tyler Rogers -64), `sp` is spin rpm. Not documented by FanGraphs, so inferred:
  CV = slurve, EBV/ESV, XBR (baserunning, from 2016), the sign wording of rXTV and wXReview.
- `web/queries.column` reads `describe` (no rebuild needed); `pipeline/build.py` logs any column that ends up
  with no description, so a column FanGraphs adds later is flagged instead of shown twice.
- `web/static/app.css`: picker rows stack (code and group on one line, explanation wrapped beneath); the
  one-line ellipsis cut every explanation at about 30 characters on a phone.
- `tests/test_catalog.py` + `tests/fixtures/stat_codes.txt` (the 579 columns). `pytest tests -q`: 94 passed. Deployed 2026-11-27 (live image holds this commit); checked on the public site at 412 px and 1104 px in Chromium.
- Rollback: `docker tag baseball-site:pre-describe-20261127 baseball-site:latest`, then `docker compose up -d
  --no-deps --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

### Follow-up, same day: checked against FanGraphs' own glossary
Asir cleared the Cloudflare check on the Accounts screen, so FanGraphs' leaderboard glossary boxes could be read
(views 48 rule violations and 49 ABS reviews are the ones that have a box; the rest show headers only).
- Confirmed: ESV = Total Strikes by Violation (= BPTV + BTV), ABS review wording (B-Rvw, B-OvrTrn, wB-Rvw ...,
  "run value = original call outcome minus overturned call outcome"; `BCorrect%` = overturned / reviews, 0 of 1,354 rows off).
- Corrected: EBV is Total Balls by Violation and equals PPTV + CPTV + DSV in every season 2023-2026 (shift violations
  also award a ball); the first version left DSV out.
- FanGraphs displays w-names where the API (and our columns) use r-names: rPPTV is wPPTV, rBTeamV is wOppTeamV on pitchers
  and wTeamV on hitters, rFTeamV the reverse, rTV is wNetPitV/wNetBatV. The picker text now carries the FanGraphs name.
- Still inferred (no FanGraphs text): CV = slurve, SLO/CUO = the slider/curve rows left after the sweeper/slurve split,
  XBR, `aa` arm angle. Don't hammer FanGraphs: 122 quick fetches from the browser got a 429 and a fresh challenge.
- Deployed from a clean checkout of HEAD (5bca941) because another session had uncommitted Players-table work
  (web/tables.py, 1,000-row cap) in this tree; that work is NOT in the live image. Rollback image `pre-fgglossary-20261127`.


## Pages of 200 rows and Season | Range (2026-11-27)
- The earlier note's "other session's uncommitted Players-table work (web/tables.py)" is this change, now committed
  (8c0ff35, on top of 5914a31) and live. Players and Teams show 200 rows a page (`web/tables.py`, shared with
  basketball: `?page=`, `?per=` 50-1000, `?sort=&dir=`, `?find=`), replacing the 1,500-row cut-off. More than one
  page: header taps and Enter in Find work across every page on the server; one page stays in-browser.
- Season menus (tables and Charts) open on Season (one menu); Range shows both ends, which move independently.
- Tests 95 passed. Browser check 114 of 114 (candidates and production). The live image includes the FanGraphs
  glossary work (`pipeline/catalog.py` with wPPTV checked in the container).
- Deployed 2026-11-27 18:50:24 UTC (12:50 PM CT). Rollback image `baseball-site:pre-pages-20261127` (the 18:38 UTC
  glossary deploy): `docker tag baseball-site:pre-pages-20261127 baseball-site:latest`, then
  `docker compose up -d --no-deps --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

## 2026-11-28: the best list's labels name the stats it ranks

Asir asked whether the baseball board ranks a third stat the way basketball's now does. It
already did: with a Depth (Z) stat set, `_score` is the mean of the three percentiles
(`chart.js`, `_score = az ? (px+py+pz)/3 : (px+py)/2`), the title switches to "Best on all three
axes", and `/api/chart` drops every row missing z (`charts.py`, the rows filter), so the simple
score is safe here. Only the copy was stale: the page subtitle said "any two stats" and the line
under the list said "on each axis" whether or not a depth stat was set.

- `chart.html`: the subtitle says the depth stat is optional; the line under the list is
  `#c-board-note`, set from the chart in `drawBoard` ("Average of the two axis percentiles..." or
  "Average of the three axis percentiles (depth included)...").
- No ranking change. Verified on the built image (Playwright, 1280 px): two axes Dodgers 97,
  Brewers 93, Rays 81, Cubs 81; z = OBP gives Dodgers 95, Brewers 95, Cubs 86, Rays 83 and the
  all-three text; clearing z restores 97/93. No console errors; `pytest tests -q`: 95 passed.
- Deployed 2026-11-28 04:06 UTC (11:06 PM ET Nov 27). Rollback:
  `docker tag baseball-site:pre-boardnote-20261128 baseball-site:latest`, then
  `docker compose up -d --no-deps --no-build baseball-dashboard` from
  `vps-infra/stacks/baseball-dashboard`.

## 2026-11-28: qualification per stat (Baseball Savant's bar for Savant's stats)

Asir asked for the basketball site's per-stat qualification here too. Basketball gives every stat
the minimum NBA.com gives it (games, makes, minutes). Baseball's official rule has only two
playing-time bars (MLB 9.22: 3.1 PA for batting rates, 1 IP for ERA and its family), so the real
per-stat difference is the source: Baseball Savant, whose stats make up the Statcast and Savant
discipline views, qualifies at a lower bar than FanGraphs. Before this, the chart and tables held
every rate to FanGraphs' 3.1 PA / 1 IP, whichever site it came from.

- **Rules** (`queries.RULES`, `rule_of`): `q` FanGraphs/MLB, 3.1 PA or 1 IP per team game, rounded
  half up (502 PA / 162 IP; unchanged). `s` Baseball Savant, 2.1 PA per team game for hitters and
  1.25 batters faced (TBF) for pitchers: the "Qualifiers" line on Savant's percentile-rank and
  Statcast leaderboards (read from the live pages, 2026-11-28). Exact, rounded up (341 PA, 203 BF at
  162), and counted against the **schedule** (`queries.scheduled_games`: the game count most clubs
  played, 162 or 60 in 2020), not a club's own games. `s` covers `pipeline.savant.SHOWN` (Sweet-Spot%,
  xwOBAcon, svZone%, svZ-Swing%, svZ-Contact%, Chase%, ChaseContact%, Edge%, svSwing%, Whiff%,
  Meatball%, MeatballSwing%, Sprint) and, for pitchers only, xAVG, xSLG, xwOBA. Hitters' xAVG, xSLG,
  xwOBA and the FanGraphs Statcast columns (EV, Barrel%, HardHit%, LA, maxEV) stay `q`: their numbers
  are FanGraphs'. Counts have no rule.
- **Checked against Savant's own lists**: for 2015-2025 the `s` rule gives the same players as
  Savant's percentile-rank qualified lists (downloaded as CSV, players with an xwOBA percentile):
  hitters 2,746 of 2,746 and pitchers 3,937 of 3,937, no extras and no misses. Using a club's own
  games instead of the schedule had let in 3 extra (Kyle Tucker 2024: 339 PA, Houston played 161;
  Harrison Bader 2020; Adam Conley 2018), which is how the schedule rule was found. Test fixture:
  `tests/fixtures/savant_qualified/2024.*.ids.gz` (251 hitters, 366 pitchers).
- **Where it applies**: tables (a player is listed when he meets the bar of any rate stat shown; a
  column whose bar he misses is greyed with the reason and sorts last; `fails` is keyed by rule, so
  `fails["s"]` and `fails["q"]` are separate), stat ranges, the percentile panel on player pages
  (each stat ranked among the players who meet its own bar; a Savant note under the panel), era-adjusted
  pools (`season_pools`, per stat), `season_best`, leader boards, the player page's span row, and
  charts. **A chart dot needs the bar of every rate stat on an axis** (x, y and z), as a basketball
  dot needs each axis's rule. Exception kept on purpose: a chart of counts alone still uses `q`, or
  bWAR against fWAR draws every hitter-season again (the 24,168-point bug of 2026-11-12). A Savant
  stat beside a count uses Savant's bar (xwOBA against saves for pitchers: 349 in 2025, was 52).
- **Over a span**: FanGraphs' cut is 1,000 PA or 300 IP; `s` gets the same share of it, scaled by the
  per-game rates (677 PA, 375 batters faced), and the sum of the schedule minimums when that is lower.
  That is a site choice (Savant publishes no multi-season rule; its custom leaderboard takes a flat
  minimum). Sprint's own Savant minimum is 10 competitive runs; we store no run count (`svSpW` is a PA
  weight), so Sprint uses the hitters' `s` bar.
- **Unchanged**: every FanGraphs-rule view. Compared production against the candidate on 13 chart
  queries (single season, span, split, era, teams, counts, pitchers): rows and need text identical; 30 of
  42 table pages (every mode but Statcast and Savant) identical. The 12 that differ list more players,
  never fewer (2025 hitters 145 -> 251, pitchers 52 -> 349).
- **Numbers (2025)**: Whiff% against Chase% hitters 251, pitchers 349 (batters faced 203 per season);
  2015-2025 season by season 2,746 hitter-seasons (equals Savant's total); combined 751 hitters at 677
  PA. Tests: `pytest tests -q`: 101 passed (6 new). Browser check at 820 and 412 px on the built image:
  tables, hint line, header notes, player page, chart, no console errors.
- Deployed 2026-11-28 04:30 UTC (11:30 PM ET Nov 27). Rollback: `docker tag
  baseball-site:pre-perstat-20261128 baseball-site:latest`, then `docker compose up -d --no-deps --no-build
  baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

## 2026-11-29: Team menu highlights on the player chart; Teams <-> Players keeps the stats

Asir: pick a team on the player chart and light its players while every other player stays on the
chart; and click Teams while looking at, say, K% against Contact% and see those stats.

- **Highlight, not filter.** The Players chart's Team menu (now "Highlight team", first option
  "None") no longer sends `team` to `/api/chart`; the data is the whole league and `chart.js` lights
  the club's dots (white ring, labelled by name) while the rest fade to 34% (`.team-on` on the svg,
  `app.css`; Find still fades to 16%). One note under the menu says how many are lit ("New York
  Yankees: 4 of 135 hitters. Qualified hitters only: lower Min PA for more."). "Only show that team"
  (`only=1` in the link) keeps the old behaviour: just the club, ranked among itself, every name
  labelled. Team plus Find: the hits are that club's players whose name matches. Percentiles, colours
  and the Best list now rank against the whole league while a team is highlighted.
- **Who counts as a club's player.** Everyone who played for it in the seasons shown, by
  **franchise**: rows carry `fids` (`queries.club_fids`: `bat`/`pit` rows plus the per-club `sbat`/`spit`
  stints, "- - -" rows skipped; a span unions its seasons, `_combine_era` unions per-season sets). A
  traded player lights under every club he played for (the old filter matched only the club on his
  season line, so a traded player never matched, and over a span only his last club did). The menu
  options carry `data-fid`; Expos seasons light the Nationals, Brooklyn the Dodgers. An old link to a
  club the menu no longer lists falls back to the code on his line. `team=` in a link now means
  highlight; the API still accepts it as a filter (old Dash links), the page just no longer sends it.
- **Teams <-> Players** (`switchView` in `chart.js`): hitters' "K%" becomes "bat:K%" and back; the kind
  (hitters or pitchers) follows what the axes name. X and Y must both exist in the other view, else
  both go back to its default pair, never half of each; Depth (Z) is kept if it exists. Season or span,
  Era-adjusted and the other settings already carried. The "Show players" button under Find uses it too.
- Tests: `test_player_chart_rows_say_which_clubs_each_player_played_for` (fids for a traded player,
  pitchers, a span by franchise, the menu's `data-fid`); `pytest tests -q`: 102 passed. Browser
  (Playwright) on the candidate and then the production container, live data, 26 checks: the whole
  league stays on the chart with a team on, names only for the club, only-mode count and URL, find plus
  team, 2000-05 range lighting Expos players and traded players (77 lit; the old filter matched 22),
  trajectories and 3D with a team, a link with `team=`, both directions of the stat carry for hitters
  and pitchers, the mixed teams chart falling back to the default pair, 412 px with no sideways scroll,
  no console errors.
- Deployed 2026-11-30 04:25 UTC (11:25 PM ET Nov 29); `chart.js?v=1a22aafa1b8`. Rollback: `docker tag
  baseball-site:pre-teamhl-20261129 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

## Era buttons and All time on every season picker (2026-12-03)

- Players, Teams, Compare and Charts: `2026 · Last 5 · All time` always (Charts gained it), and in
  Range mode a row of eras (`web/eras.py`): 19th century 1871-1900, Dead ball 1901-19, Live ball
  1920-41, Integration 1942-60, Expansion 1961-76, Free agency 1977-93, Steroid 1994-2005,
  Post-steroid 2006-14, Statcast 2015-now. Conventional boundaries, not an official MLB list;
  Statcast split off because Savant's data starts in 2015. The era matching the seasons is lit.
- Rollback image: `baseball-site:pre-eras-20261203`.

## Find and highlight takes several names (2026-12-03)

- Picking a suggestion (or Enter) adds the name as a chip with an x and clears the box; Backspace in
  the empty box drops the last chip, "Clear all" shows from two chips. Text typed but not picked
  still lights up as before. Suggestions skip names already picked.
- A picked name matches exactly when someone on the chart has it (Ken Griffey is not Ken Griffey
  Jr.); typed text, or a name nobody has, matches anywhere in the name, as before.
- Links repeat the parameter (`find=A&find=B`); one-name links and the player pages' Career charts
  links still work. Team charts light each named player's own clubs (one /api/chart/find lookup
  per name, cached). The note under the box names every name that lit nothing.
- Rollback image: `*-site:pre-multifind-20261203`.

## Commons photos for players MLB has no headshot of (2026-12-03)

- Asked by Asir after Matt Stairs (1992-2011) showed MLB's silhouette. MLB's image server has no
  headshot for most players who retired before about 2010: asked without its default it answers
  404 (with it, as the page asks, the silhouette). `pipeline/photos.py` finds a freely licensed
  photo on Wikimedia Commons for those players; MLB stays first for everyone it has.
- Matching, by id only: Wikidata items with an image (P18) and an MLBAM (P3541), FanGraphs (P3574,
  = our pid) or Baseball-Reference id (P1825, joined through the bWAR files' mlb_ID). Left out: a
  player with two candidate items or an item two players match; a file two items link to; a file
  whose name lacks his surname (Wikidata's image for Jeff Schneider was "Cal Ripken Jr. in
  1993.jpg", Red Badgro's "Red Grange 1925.jpg"; 151 of 7,278 files, misspellings and Japanese
  names among them); an uncropped file whose name joins two people ("Joe Cobb and Ty Cobb.jpeg").
  Of several files the most nearly 2:3 one is shown (130 items have more than one).
- First run (2026-12-03): 11,884 players matched, 7,414 of them without an MLB headshot, 7,109
  photos. Licenses: public domain 5,480 (vintage cards, Bain News Service), CC BY / BY-SA 1,488,
  CC0 133. Every era: ~430 in the 1890s, ~730 in the 1910s, ~800 in the 1980s.
- Wikimedia's rules, all learned the hard way: (1) API limits are 10 requests a minute without
  contact details in the User-Agent and 200 with them (USER_AGENT has the site URL; one request a
  second, Retry-After honoured; a rate-limited run keeps what came and `pending` makes the next
  cycle go on). (2) Thumbnails only in the standard widths 120/250/330/500/960 (192 px answers
  400); hotlinked originals answer 429 for 10 minutes. Every photo is a thumbnail on
  thumb.wikimedia.org, even for a small original (250 px of a 239 px file is served). (3) The API
  now adds `utm_` queries to addresses; they are stripped.
- Caches in `/data/photos`: `mlb.json` (MLB's answer per MLBAM id: a photo asked again after 180
  days, a 404 after 28, or 7 for a player in the latest season), `commons.json` (file details,
  60 days), `photos.json` (what the build reads). The updater checks once a week (ISO week in
  updater-state.json `photos_checked`); with the caches warm a check is one SPARQL query, ~10 s.
- Build: table `photos(pid, url, page, artist, license, license_url)`; schema 8. New code serves a
  schema-7 database (no table: MLB headshots as before), so the rebuild after deploy is safe.
- Page: the Commons photo in the same 88x132 frame, and under the clubs "Photo: <artist> ·
  <license>" (artist links to the file page, license to its deed; "Wikimedia Commons" when the
  author is unknown). The offline copy lists this season's Commons photos whole (second photo
  group); the service worker caches thumb.wikimedia.org and upload.wikimedia.org like MLB's host.
- Layout fix found while checking: above 860 px the facts block now takes the room beside the
  photo (`flex: 1 1 240px; min-width: 0`), so a player with many clubs (Stairs, 14) no longer has
  his photo on a row of its own above his name. Phones keep the photo above the name.
- Checked: 48 random photos in Chromium (all load; mostly portraits and cards, a few distant
  action or group shots, no wrong names seen); Stairs, an unknown author, a long credit, a small
  original, Judge (MLB) and Schneider (wrong file dropped: silhouette) at 1280 and 412 px.
- Tests: `tests/test_photos.py` (ids, matching, thumbnail widths, the name checks, credits, a fake
  network end to end with caching and a 429 mid-run), site tests for the page, the credit and a
  schema-7 database, the offline manifest's photo groups. `pytest tests -q`: 120 passed.
- Rollback image: `baseball-site:pre-photos-20261203` (its updater rebuilds to schema 7).

## Commons photos: the description counts too; Wikidata errors listed (2026-12-03, later)

- The surname-in-file-name check left out 310 files. Checked against each file's Commons description
  and depicts (P180): 241 are him by description or depicts tags (misspelt file names, Japanese and
  Korean names, coach crops from dugout photos), 7 are someone else, the rest unclear or plausible.
  `described_as_him()` now accepts a file whose description is about him: his surname among its first
  8 words, as a whole word (or two run together; never inside a word, so Ott is not Scott), and no
  sign of others in it ("(left)", "(center)", "left to right", "from left", "pictured are", "while",
  "alongside", "and <Name>"). Depicts tags are not read.
  A file named for him still beats one only described as him (else Gene Kingsale's cropped portrait
  lost to a distant Dutch game photo that is closer to 2:3). Descriptions are cached in commons.json
  (`desc`); entries cached before this are asked again once (~150 requests). The 7 wrong files and 3
  unclear ones stay out either way.
- Result: 7,109 -> 7,161 photos (52 added, none removed or swapped). A first, looser version (surname
  anywhere in the description) was live 2026-12-04 00:51:29-00:57:56 UTC (7:51-7:57 PM EST Dec 3) with 73 added; reading all 73 descriptions found
  ~15 group shots and one wrong man (Chris Gwynn's "photo" was Chih-Hsien Chiang; the description
  quotes Gwynn about him). All of those fail the rule above; it also drops 3 good single portraits
  (Al Schacht, Chet Laabs, Jody Reed), which is the right trade.
- Wikimedia's thumbnail host rate-limits bursts from one address (about 15 of 119 images loaded at once
  answered 429, Retry-After 10). A player page asks for one photo; the offline copy's photo download
  (sync.js) retries failures later. No current-season player uses a Commons photo today anyway.
- The 7 wrong Wikidata images (Lane Adams: actress Edna Best; Todd Dunwoody: a game-character sketch;
  Red Badgro: Red Grange; Jeff Schneider: Cal Ripken Jr.; Bert Shepard: Adam Jones; Chick Lathers: Hughie
  Jennings; Ed Porray: Charlie Hanford), with proposed fixes and replacements:
  `~/archive/baseball-photos/wikidata-image-corrections-2026-12-03.md`. When Wikidata is corrected,
  the weekly check picks up a new image by itself.
- Rollback image: `baseball-site:pre-photodesc-20261203` (same schema; the next weekly check rebuilds the old set).

## Stat ranges on Charts (2026-12-03)

- Filters card: **+ Stat range** (stat picker, At least / At most, chips that reopen or drop, Clear
  all), as on basketball. Same `?f=` as the Players and Teams tables (`f=HR:30:,K%::20`); team charts
  name the side (`f=bat:HR:200:`, `pit:ERA::3.5`). Values as the table shows them (K% 25 = 25.0%, AVG
  .300, IP 150.1 = 150 1/3, `ranges.passes`); reversed ends swapped, last wins, at most 8, unknown
  stats dropped.
- The server filters (`charts.chart_ranges`, `f` in `payload_key`): each ranged stat is fetched with
  the axes and travels as `f0`, `f1`... (tooltip, CSV). Always the stat itself, never an era
  percentile. Over a span it is the span's total; era-adjusted over a span, whose points are built
  season by season and combined, `_span_range_values` puts the span totals on (players by id over the
  same league and ages, clubs by code over their seasons with it). Under Qualified a ranged rate stat
  adds its qualifier (`_rules(axes, rngs)`). Filtering happens before the 20,000-point cap, so a
  ranged all-time season-by-season chart can draw.
- Hitters / Pitchers and Teams / Players drop the ranges.
- Tests: two new; `pytest tests -q`: 124 passed. Live data (candidate, then the production
  container), each result compared with the same chart with the ranged stat on an axis: 2025 HR >= 30
  is 32 qualified hitters; K% <= 20 (72); 2015-24 HR >= 200 (34); 50-HR seasons 1995-2024 (32);
  era-adjusted 2015-24 HR >= 200 with span totals; 2024 teams with 200+ HR (6); team era span
  ERA <= 4 (9 clubs); IP >= 150.1 (69); plus the UI flow at 820 and 1280 px. 25 checks.
- Deployed 2026-12-04 04:00:52 UTC (11:00 PM ET Dec 3), site container only (the updater keeps its
  image until it is next recreated; nothing it runs changed). Rollback: `docker tag
  baseball-site:pre-ranges-20261203 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

## Charts laid out like a Stathead finder (2026-12-03)

- Same layout as basketball (see its NOTES): Current search sentence ("For single seasons, hitters in
  2025, qualified (502 PA per season), with **HR >= 30**, sorted by descending Score. fWAR against
  wRC+: 32 hitters."), Show/Hide criteria, Search (Teams/Players, Hitters/Pitchers, seasons and eras as
  quick picks), Chart (X, Y, Depth, presets, Era-adjusted), **Statistical filters** (Min PA/IP, then
  stat >= / <= / = value rows), Team filters (highlight, league), **Biographical filters** (age quick
  picks, position), Display; **Query results** table (name, season(s), age, team, PA/IP, axes,
  filtered stats not on an axis, Score), sortable, 200 a page.
- Rows on one stat make one `?f=` range; the server filters (charts.chart_ranges), so a change loads
  again (typing waits 450 ms). The CSV keeps its FanGraphs-style format and follows the table's order.
  A server error (too many points) shows in the search sentence.
- Tests: chart test updated; `pytest tests -q`: 124 passed. Playwright at 1180 px on a candidate and
  then the production container, 27 checks, each result compared with the same chart with the filtered
  stat on an axis (HR >= 30: 32; 30-40 from two rows: 25; plus K% <= 20: 6; sort and CSV order; typing
  pause; Pitchers clears; IP >= 150.1: 69; 20s quick pick; era span HR >= 200: 34; teams 200+ HR: 6).
- Deployed 2026-12-04 04:34:11 UTC (11:34 PM ET Dec 3), site container only. Rollback: `docker tag
  baseball-site:pre-stathead-20261203 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard` from `vps-infra/stacks/baseball-dashboard`.

## Sort by on Players and Teams (2026-12-04)

- Same control as basketball (see its NOTES): picker over `ranges.columns_for(kind)` (team view
  without the duplicated Record group) plus Player/Team/Age or First season; Descending / Ascending.
- `views._sort_column` adds a sort stat the view lacks as a column, so `player_table` computes it.
  Qualifier rules still apply: sorting by K% puts hitters under 3.1 PA per team game last and greyed,
  as a header tap does.
- Tests: `test_sort_by_any_stat`; `pytest tests -q`: 125 passed. Playwright as basketball (K% lowest
  first from Standard, HR across pages, ISO on Teams, header-tap sync on the one-page Teams table).
- Deployed 2026-12-04 05:20:39 UTC (12:20 AM ET). Rollback: `docker tag baseball-site:pre-sortby-20261204
  baseball-site:latest`, then `docker compose up -d --no-deps --no-build baseball-dashboard` from
  `vps-infra/stacks/baseball-dashboard`.

## Menus after Back/Forward (2026-12-04)

- Safari's back-forward cache showed a restored page with a menu still on the value picked just
  before leaving it (Judge: Back to `?pseason=2016` showed the 2016 ranks under a menu reading
  2018). `app.js` now puts every `select[data-nav]` and `.spanpick` menu back to the server's
  `<option selected>` on `pageshow`, as on basketball.
- Checked in WebKit (`/home/ubuntu/archive/basketball-year-selectors-20261204/check_baseball.py`) at 1366x1024 and
  412x915: before 12 of 14 (both Back checks failed), after 14 of 14 on the production container;
  on https://baseball.asir.dev in Chromium, pick, pick, Back, Forward all matched. `pytest tests -q`:
  125 passed.
- Deployed 2026-12-04 11:38 UTC. Rollback: `docker tag baseball-site:pre-backrestore-20261204
  baseball-site:latest`, then `docker compose up -d --no-deps --no-build baseball-dashboard` from
  `vps-infra/stacks/baseball-dashboard`.

## Charts: stacked criteria columns, Career year and Rookie status (2026-12-04)

- Layout as basketball (see its NOTES): three `.ccol` columns, two under 1100 px, one under 700 px.
- Career year: every season he batted or pitched in the data (Negro Leagues and 19th-century majors
  included), `db.career_seasons` / `career_year` / `in_years`; ends as on basketball (1 first, -1 last).
- Rookie status, Stathead's standard (read from its Status Filters note): the season he passed more
  than 130 AB or 50 IP since 1971, 90 AB or 45 IP before (applied back to 1871). Stathead also uses
  45 days of service time (data from 2009); this data has no service time, so a player who lost
  rookie status on days alone shows a later season. `db.rookie_seasons` -> (all majors, AL/NL); a
  traded player's AL/NL share comes from his stints. `rookie=1` AL/NL (Jackie Robinson 1947), `mlb`
  all majors (Robinson 1945, Kansas City), `0` after the AL/NL rookie season. Checked on the real
  data: Trout 2012 (123 AB in 2011), Mays 1951, Doby 1943 / 1948, Paige 1927 / 1948, Judge 2017,
  Gunnar Henderson 2023. First call takes 1.7 s per worker (cached per database version).
- `age` passed through db.table / queries.lines_for is now the whole Biographical set
  (age min, age max, career year from, to, rookie); `db.keeps` tests one player-season.
  Single-season dots carry `yr`; the results table gets a Yr column with a career filter on.
- Tests: `test_rookie_rule` (pure rule: Trout, Robinson, exactly 130 AB, the 1971 switch, 50 1/3 IP),
  `test_in_years`, `test_chart_career_year_and_rookie` (fixtures are 1955 and 2024 only, so rookie
  sets = players past that era's limits), `test_chart_career_year_over_a_span`. 129 passed.
  Playwright 23 checks on candidate and production containers.
- Deployed 2026-12-04 17:16:25 UTC (12:16 PM ET). Rollback: `docker tag baseball-site:pre-bio-20261204
  baseball-site:latest`, then `docker compose up -d --no-deps --no-build baseball-dashboard`.

## Charts: Highlight follows the league filter; leagues and divisions in Highlight (2026-12-04)

- Reported: "Highlighting by league is broken" (League NL with the Red Sox highlighted lit 224
  hitters such as Dawson, Perez and Cepeda), then "for league set to NL, Chipper Jones wasn't
  highlighted". Cause: `club_fids` gave every club a player was on in the seasons shown, whatever the
  league, while the League menu filters the data to that league's play. And League was a filter,
  while he expected a highlight, like basketball's East/West.
- `queries.club_ties(kind, lo, hi, league)`: franchise ids and leagues/divisions per player, counting
  only club-seasons inside the League filter (T.in_league, per season and stint, so the Astros are NL
  to 2012 and Devers 2025 is BOS on an AL chart, SF on an NL one). The payload's `league_fids` lists
  the clubs in the filtered league over the span. The Team note says "The Boston Red Sox did not play
  in the NL in 1871-2025..." when a pick never did.
- Highlight (was "Highlight team") has Leagues (American League, National League) and the six
  divisions above the teams; each dot carries `lgs`. The filter row now reads "Count play in" with
  "All of MLB", "AL only", ... options. Measured 1871-2025: NL highlight lights 3,488 of 4,502
  qualified hitters (Chipper, Bonds and Ruth, who played for the 1935 Braves; not Williams or Ortiz).
  Red Sox: 661 on All of MLB, 519 on AL only, none on NL only.
- Tests: `test_team_highlight_follows_the_league`; 130 passed. Playwright, 18 checks on candidate and
  production containers.
- Deployed 2026-12-04 17:41:06 UTC (12:41 PM ET). Rollback: `docker tag baseball-site:pre-lghl-20261204
  baseball-site:latest`, then `docker compose up -d --no-deps --no-build baseball-dashboard`.

## Labels: one meaning per setting (2026-12-05)

- Asir: Standouts, More and All gave the same 23 names on a Yankees-only chart. Causes: "only" made
  Standouts name every club dot (asked for 40), a highlighted club took a fixed 24 names first under
  every setting, and labels were placed in data order whenever every dot was wanted. On a phone
  about 23-30 names fit, so all three settings hit the same ceiling.
- Now (`labels2d` in `chart.js`): Standouts 8 (phone) / 16, More 16 / 36, All every dot that has
  room, on every player chart. Highlighted club or league (not "only"): its dots go first and
  Standouts names only them, at the same counts. Searched names and trajectory lines are named
  under any setting (up to 24). A team chart of 40 or fewer dots names every team (was every team
  at any size). Labels are always placed in standout order.
- When names run out of room the hint under the chart starts "23 of 53 names fit, zoom in for the
  rest".
- Checked on production with `/home/ubuntu/archive/chart-labels-20261205/check_labels.py` (Chromium,
  412 px and 1366 px), Standouts / More / All / None:
  Yankees only 2017-26 AVG vs wRC+ (53 dots) 8/16/23/0 phone, 16/36/41/0 desktop; Yankees
  highlighted (1,366 dots) 8/16/30/0 and 16/36/110/0; league 8/16/30/0 and 16/36/116/0.
- Rollback image `baseball-site:pre-moreLabels-20261205` (before all of today's chart changes).

## Find adds a player to a club-only chart (2026-12-05)

- With a club selected and "only" on, Find and highlight searched only the club's players, so
  "Arra" matched no one beside the Yankees. "Only" now keeps the club plus anyone searched by name
  (note reads "on the Yankees only, plus the names you searched"). Percentile colors are ranked
  over that combined set. Checked on production: Yankees only 2017-2026 AVG vs OBP + Arraez = 58
  seasons (53 + his 5 qualified ones, 2022-26), all five labeled and highlighted.

## Headshots kept on this server; percentile card opens on the latest full season; views redraw in place (2026-12-05)

- Asir: Michael Soroka's page showed a home plate on navy instead of his photo. MLB's image server
  sends that one placeholder (HTTP 200, the same bytes, md5 `a36efef7...` at w_192) for every
  player on a 40-man roster since the lockout began (2026-12-02): all 40 Yankees, Judge, Soto,
  Ohtani; mlb.com's own roster pages show it too. Retired players' headshots still came through.
  `photos.py` only looked for a Commons photo on a 404, so these players got the placeholder.
- `pipeline/headshots.py` (new) keeps every player's headshot on the data volume
  (`/data/photos/heads/<sha1:16>.<ext>`, `heads.json`): MLB's at 192 px, asked without MLB's
  default (404 = none). Bytes shared by 3+ players are a placeholder: never kept, remembered in
  `heads.json`. A kept photo is replaced only by a different real one, never by a placeholder,
  404 or error. Players MLB withholds get ESPN's headshot (a.espncdn.com combiner, cropped to
  176x264, WebP ~7 KB), matched by id only: Smart Fantasy Baseball's id map (MLBID -> ESPNID) and
  Wikidata P3541/P3571; disagreeing or shared ESPN ids are left out. Rechecks: MLB photo 28 days
  (latest season) / 180; placeholder 7 (picks MLB's photos up again when the lockout ends); 404 7
  (latest season) / 90; ESPN 60, miss 28. Runs weekly before `photos.py` and on a schema rebuild.
- `photos.py` no longer asks MLB (no HEAD requests, `mlb.json` unused): Commons is for players with
  no kept headshot. `build.py` (schema 9) writes kept headshots into `photos` as `/heads/<file>`
  (artist MLB/ESPN, no page/license, so no credit line) ahead of Commons. The site serves
  `/heads/<name>` from the volume with `immutable` caching; players with no photo get
  `static/silhouette.svg` (was MLB's generic silhouette). The offline copy lists this season's
  photos as one group of addresses; the service worker treats `/heads/` like `/logos/`.
  The image now has Pillow (13.0.0), used only by the updater.
- Percentile card default: an active player opened on his latest *qualified* season, so Soroka
  (qualified only in 2019; 116 IP, 473 batters faced in 2026) opened on 2019. Now
  `views.pct_default`: span, retired -> career, else his latest season meeting Baseball Savant's
  percentile-rank bar (2.1 PA / 1.25 batters faced per team game; `row["regular"]`), else his latest
  season. Soroka opens on 2026; a hitter hurt this year opens on last year.
- Player and team pages: the table views (Standard, Advanced, ...) and the percentile Seasons menu
  were links/menus that loaded the whole page. Now (`data-swap` on `mode_seg` and the menu,
  `swapIn` in `app.js`) the page at the new address is fetched and only that section is replaced;
  the address follows with `replaceState` (Back still leaves the page); any failure loads the
  address normally. Sorting, the league-average toggle and the season-span taps are delegated
  listeners, so a redrawn table keeps them. Leaderboards still load (their filters change everything).
- First run (2026-12-05, 82 s with MLB's CDN warm): 21,373 players with an MLBAM id; 4,365 MLB
  photos kept, 15,690 answered 404, 1,318 withheld (one placeholder, `ab073ac4bcebb282`); ESPN ids for
  1,210 of the withheld (SFBB map 3,979 rows + Wikidata 7,264 pairs), 1,189 photos. Rebuilt photos
  table: 12,742 rows, 5,554 served from `/heads/`. Commons now 7,188 (was 7,161).
- Learned on the way: (1) SFBB's server answers a User-Agent containing "python-requests" with 406
  (USER_AGENT drops it). (2) WebP `method=6` took 1.7 s a photo on this ARM host; `method=4` 13 ms for
  5% more bytes. (3) The image's Python 3.12 has no `.webp` MIME type, so `/heads/` names each type
  (`HEAD_TYPES`); without it the offline copy, which keeps only `image/*`, would skip ESPN photos.
- Tests: `test_headshots.py` (3), photo, percentile-default and swap tests in `test_site.py`;
  `pytest tests -q`: 137 passed. Browser check `/home/ubuntu/archive/baseball-headshots-20261205/check_swap.py`
  on a candidate container: 18 of 18 in Chromium and WebKit (no reload, columns change, no jump,
  sort / toggle / menu after a redraw, span load, team page, teams sort, no page errors); again on
  https://baseball.asir.dev after deploy: 18 of 18 in both.
- Deployed 2026-12-05 19:19 UTC (both containers; schema 9 rebuild), site again 19:24 UTC (MIME fix).
  Rollback: `docker tag baseball-site:pre-heads-20261205 baseball-site:latest`, then
  `docker compose up -d --no-build` from `vps-infra/stacks/baseball-dashboard` (the schema-8 code
  rebuilds the database on start; `heads/` and `heads.json` on the volume are then simply unused).

## Compare: the basketball site's board, a Share image, careers by age (2026-12-05)

Asked: "Let's fix the compare page ... make it look nicer and have a nice little
share/download/copy button", for both sites. `web/compareboard.py`,
`templates/_compare_board.html`, `static/compare.css`, `static/compare.js` and
`static/chartimage.js` are the same files as on basketball.

- Before: a plain table, names only, two columns spread over 1,280 px, and on a phone the fourth
  player's column was off screen.
- The board: a column per pick with his headshot (the ones kept on this server, `/heads/`; initials
  when there is none), name, and his seasons in the span (his team for a single season), an x that
  removes him; under every number a bar in the column's colour; the row's best in green. On a phone
  the label column shrinks to the stat's name, so four columns fit 360 px with no sideways scroll.
- A Commons photo is never shown here (`charts._compare_photo`): it needs the credit line that only
  the player page carries, and the Share image could not carry it.
- Best is judged as shown (two numbers that read the same both win; a row where everyone reads the
  same has no winner). Bars run on a track from the row's lowest value (or zero) to its highest (or
  zero), so negative BaseRunning or Fielding runs grow leftwards from zero.
- Under the board (beside it from 1,100 px with one or two picks): whole careers by age, so Ruth
  and Judge share an axis. Hitters: fWAR, wRC+, home runs. Pitchers: fWAR, ERA+, K-BB%. A rate is
  left out for a season under 100 PA or 20 IP (`COMPARE_TREND_FLOOR`); the span picker does not
  change these charts.
- Share (top right of the board): Download PNG, Copy image, Share... where the browser shares files
  (Safari on iPad, Chrome on Android), Copy link, and Share link... where it shares text only
  (Firefox on Android). The image is `compareboard.card()`, an SVG the server draws into the page
  (hidden), made a PNG by chartimage.js under the title ("A vs B"), "Batting · 2016–2026" and
  "baseball.asir.dev · Data: FanGraphs, Baseball-Reference (bWAR)".
- `charts.compare` builds the board and its links (it runs inside the request), so `views.compare`
  is unchanged. `svg.trend`: `ticks`, the last label ends at the chart's edge, the label before it
  steps aside, and a chart of counts does not dip below zero.
- Done beside the headshots work of the same afternoon (another session, commits 93e9793 and
  26a9136): written in a git worktree, rebased onto those commits, and the image built from a
  `git archive` of main, not from the working folder.
- Tests: `tests/test_compare.py` (5); `pytest tests -q`: 142 passed.
- Browser checks (`/home/ubuntu/archive/compare-page-20261205/`) on https://baseball.asir.dev after
  the deploy: `ui_check.py mlb`, 20 checks at 412 and 1,366 px (every cell on screen with 2 and 4
  columns, search adds a column, x removes one, Pitching, one season, photos loaded, no console
  errors); `share_check.py`, 7 checks (PNG downloaded, Copy image leaves an image/png on the
  clipboard, Copy link leaves the address, Share hands a stubbed share sheet one PNG file), and the
  download in WebKit; the chart page's camera menu still has its two items. The real share sheet
  and a real phone or iPad were not driven.
- Deployed 2026-12-05 19:29:39 UTC (2:29 PM ET), site container only. Rollback: `docker tag
  baseball-site:pre-compare-20261205 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard` (that image is the headshots deploy of 19:23 UTC).

## Honors: what a player won, and a Hall of Fame marker (2026-12-05)

Asked, after the Compare rebuild: "add like awards, all star selections, etc to it too. And a hall
of Fame market. That should go on the player page too?" ("market" read as marker). On both sites;
`web/honors.py`, `templates/_honors.html`, `static/honors.css` and the Compare files are the same
files as on basketball.

- Player page: a gold "Hall of Fame 1936" marker beside the name, and under the header a chip per
  honour with its count and years: "7× World Series champion 1915, 1916, 1918, 1923, ...",
  "3× MVP 2022, 2024, 2025". Joe Torre's reads "Hall of Fame 2014 · manager": he played 18 seasons
  and is in the Hall as a manager.
- Compare: the marker under each pick's name ("HOF 1936" in a phone's column), and under the stats
  a "Career honors" section: WS titles, MVP, Cy Young, All-Star, Gold Glove, Silver Slugger, each
  only when one of the picks has it. Career totals whatever span is on show. A dash, not a zero,
  when the award was first given after he retired (Ruth's Silver Slugger). The Share image carries
  both; its source line becomes "FanGraphs, Baseball-Reference (bWAR, Hall of Fame), MLB (awards)".
- Awards (`pipeline/honors.py`): MLB's Stats API, `/api/v1/awards/<id>/recipients`, 35 award ids,
  joined on the MLBAM id. All 11,624 awards given found their player; nobody is matched by name.
  World Series champions from 1903, MVP, Cy Young, Rookie of the Year, All-Star from 1933, Gold
  Glove, Silver Slugger, Platinum Glove, WS/LCS/All-Star Game MVP, Hank Aaron Award, Reliever of
  the Year, All-MLB, Comeback Player, Roberto Clemente.
- MVP includes the Chalmers Award (1911 to 1914) and the League Awards (1922 to 1929), as
  Baseball-Reference counts them, so Ruth has 1923. All-Star counts selections: two games a year
  from 1959 to 1962, so Aaron has 25 in 21 seasons. J.D. Martinez's two Silver Sluggers of 2018
  both count. The Edgar Martinez DH award is left out: the API has it from 2004 only.
- Hall of Fame: Baseball-Reference's list (`/awards/hof.shtml`, one request, kept 30 days) for the
  year and what each was inducted as; its ids are joined to MLBAM ids through the bWAR files.
  MLB's own list has no "inducted as", dates five members by their election, not their induction,
  and lacks eight members. Negro Leagues members have no MLBAM id on FanGraphs: matched by name and the seasons
  Baseball-Reference lists (the same first and last season when two share a name: Joe Williams,
  Willie Wells). Bill Foster is "Willie Foster" on FanGraphs (`ALIASES`). All 281 members
  inducted as players are matched, plus 19 managers, 8 executives and 2 umpires who also played.
- The page comes without a charset and `requests` read it as Latin-1: "José Méndez" matched
  nobody on the first production run (307 members, not 310). It is decoded as UTF-8 now, with a test.
- `honors.json` sits beside `baseball.sqlite` (155 KB, 3,346 players; in the offline copy too).
  The updater rebuilds it once a week, after the build; a failed check waits for the next day.
- Tests: `tests/test_honors.py` (8); `pytest tests -q`: 150 passed.
- Browser checks (`/home/ubuntu/archive/honors-20261205/`) on https://baseball.asir.dev after the
  deploy: `honors_check.py mlb`, 36 checks at 412 and 1,366 px in Chromium and WebKit (marker text
  and colour, chips, nothing off screen, a player with no honours unchanged, the board's rows and
  values, the marker under the right columns, the Share card); `ui_check.py mlb` (20) and
  `share_check.py` (7) again. A real phone or iPad was not driven.
- Deployed 2026-12-05 20:13:12 UTC (3:13 PM ET), site and updater. Rollback: `docker tag
  baseball-site:pre-honors-20261205 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard baseball-updater`. The old code ignores `honors.json`.

## Salary, contract and transactions on the player page (2026-12-05)

Asked: "Let's add salary info/transaction history on the player pages too." On both sites;
`web/ledger.py`, `templates/_ledger.html`, `static/ledger.css` and `pipeline/ledgerdb.py` are the
same files as on basketball. The two sections sit at the foot of the page, under the career tables.

- **Salary**: one row a season with the club, the figure and a bar, a total, and "$199.5M over 10
  seasons" in the heading. Source: the `salary` column of Baseball-Reference's daily WAR files,
  which `pipeline/bwar.py` already downloads, so no new request. 50,443 rows for 10,943 players,
  1871 to 2026; 33,378 of them from 1985 on. Baseball-Reference has a figure for about half of all
  player seasons (Ohtani's 2020 is missing), and a season without one is left out, which the note
  under the table says. Its club code becomes the site's by a vote of the players who spent that
  whole season with one club in both sources; no row was left without a club.
- **Contract**: for a player under contract, a line over the table ("9 yr, $360M (2023-31) · Full
  no-trade clause · Service time 10.051") and the seasons ahead in grey, with a chip for an option,
  an opt-out or an arbitration year. Source: FanGraphs' RosterResource payroll pages, one per club,
  read from the page's embedded data (the API behind it answers this server with an empty body).
  722 players: 316 with a deal, 406 with only their years of club control ("1 yr, TBD (2027)" is
  not shown as a deal). Ohtani's seasons ahead read $70,000,000 against Baseball-Reference's
  $28,216,944 for 2024 to 2026: the first is the face value, the second discounts the deferred
  $68M. The contract line says so ("$68 million deferred annually...") and About explains it.
- **Transactions through 2009**: Retrosheet's transaction file (101,594 records back to 1873). It
  holds codes, so the sentences are written here: "Purchased by the New York Yankees from the
  Boston Red Sox for $100,000." A trade names who went with him and who came back, cash included,
  and a player to be named is dated ("Joaquín Arias (sent Apr 23, 2004)"); his own line reads
  "completing the trade of Feb 16, 2004". Clubs carry the name of the day (New York Highlanders
  until 1913; Federal League clubs from Retrosheet's list of every code). A year or month nobody
  recorded shows as "1905" or "Jul 1905". Retrosheet ids are matched to MLBAM and FanGraphs ids
  with the Chadwick Bureau register. 71,478 lines for 15,164 players.
- **Transactions from 2010**: MLB's transaction wire (Stats API `/transactions`, `sportId=1`), a
  month at a time, in MLB's words, plus the draft from `/draft/<year>`. 151,535 lines for 5,697
  players. 113,573 of them are injured-list moves, options, recalls, assignments and the like:
  hidden until "Every move" is ticked (CSS only, `:has()`; no script). Number changes and All-Star
  rosters are dropped (every player "changed number to 42" each April 15). 2010 is the seam
  because the wire is thin before it: 31 items for July 2008, 1,098 for July 2010.
- Found by looking at Edwin Jackson's page, not by a test: the wire gives a trade one id and lists
  it once per player, so dropping repeated ids kept only the first man of each trade. Jackson had
  no trades after 2009. Repeats are now the same id for the same player (2,178 trade lines came
  back), with a test.
- Retrosheet's notice ("The information used here was obtained free of charge from and is
  copyrighted by Retrosheet...") is under every transaction list and on About.
- `ledger.sqlite` sits beside `baseball.sqlite` (24 MB; in the offline copy too); what was fetched
  is in `/data/ledger/` (6.6 MB). The updater rebuilds it once a week, after the build: the
  Retrosheet file is read once and kept, a wire month is asked for again only until three weeks
  after it ended, and the 30 payroll pages are read each week (the previous contracts stay if one
  fails). The first build was seeded from this session's fetch, so production fetched nothing.
- Not done: salaries are not on Compare, and there is no inflation adjustment.
- Tests: `tests/test_ledger.py` (10); `pytest tests -q`: 160 passed.
- Browser checks (`/home/ubuntu/archive/salary-tx-20261205/toggle_check.py`) on
  https://baseball.asir.dev after the deploy: 20 of 20 at 412 and 1,366 px in Chromium and WebKit
  for Ohtani, Edwin Jackson, Ruth, Judge and José Molina (nothing off screen, the minor moves
  hidden, all shown after the tick). Screenshots in the same folder. A real phone or iPad was not
  driven.
- Deployed 2026-12-05 21:06:29 UTC (4:06 PM ET), site and updater. Rollback: `docker tag
  baseball-site:pre-ledger-20261205 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard baseball-updater`. The old code ignores `ledger.sqlite`.

## Compare: rows with a negative number are drawn around a zero mark (2026-12-05)

Asked: "We need to fix the comparison bars for stats that go into the negative like base running
and defense." (Earlier the same day: why does Ohtani's base running bar look like that, beside
Judge's.) On both sites; `web/compareboard.py`, `templates/_compare_board.html`,
`static/compare.css` and `static/compare.js` are the same files as on basketball.

- What was wrong: a row with a negative ran from its lowest value to its highest, with zero
  wherever that put it and nothing to mark it. Judge at -9.1 filled the left 30% of his track and
  Ohtani at +21.7 the right 70% of his: the two looked like shares of one bar, Judge's like a short
  positive bar, and Ohtani's as if its start were missing.
- Now: on a row where a number shown is negative, zero is the middle of every track, with a mark
  there (2 px, taller than the bar). A positive runs right of the mark and a negative left, each
  against the largest size in the row: +21.7 fills the right half, -9.1 is 9.1/21.7 of the left
  half. Both below zero (Dunn -129.9, Jeter -137.1 fielding runs): both run left. A number that
  reads zero on such a row (Ohtani's 0.0 fielding runs beside Soto's -24.6) gets the mark alone.
- A row with no negative is as before, from the left edge against the row's largest, so most of
  the board has not changed. The price on a row around zero is half the length for each bar.
- Negative is as shown: -0.04 reads "0.0" and does not turn a row around zero.
- A negative's bar is held by its right end (`right:50%`), so the 2 px minimum of a very small
  one grows leftwards, away from the mark, not across it (Judge's -0.5 in 2024).
- The Share image draws the same (`card()`), with the mark as a line over the bar's end.
- The note under the board gains one sentence when a row has a mark, straight after the one about
  bars: "A mark in the middle of a bar is zero: a positive runs right of it, a negative left."
  `compareboard.build` adds it, so the views' own notes are unchanged.
- Also changed, not asked for in that message: the Share image's footer no longer starts with the
  site's address ("baseball.asir.dev · Data: ..."), only the data source, as the chart images
  have been since he asked for the address to be left off saved images. One line in `compare.js`.
- Which rows: batting has Batting, BaseRunning and Fielding runs (and the WARs when someone is
  below replacement). No pitching row went negative in the pairs tried.
- Tests: `tests/test_compare.py` (a new test and four new assertions); `pytest tests -q`: 161
  passed.
- Browser checks (`/home/ubuntu/archive/compare-zero-20261205/`) on https://baseball.asir.dev
  after the deploy, at 412 and 1,366 px in Chromium and WebKit: `zero_check.py` measures every
  bar on five boards (the mark at the middle of the track, a negative ending at it, a positive
  starting at it, each length its size against the row's largest, no mark on other rows, the note,
  nothing off screen): 30 of 30 in each engine. Run against the old code first, it failed on
  BaseRunning as it should. `ui_check.py mlb` (20) in both, counting tracks, not fills, under
  every number; `share_check.py` (7). Before and after screenshots in the same folder. A real
  phone or iPad was not driven.
- Deployed 2026-12-05 22:28:53 UTC (5:28 PM ET), site and updater. Rollback: `docker tag
  baseball-site:pre-zero-20261205 baseball-site:latest`, then `docker compose up -d --no-deps
  --no-build baseball-dashboard baseball-updater`.
