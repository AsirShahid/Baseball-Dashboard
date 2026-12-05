"""Keep the data fresh: fetch from FanGraphs, rebuild baseball.sqlite when it changed.

  python -m pipeline.updater --csv-root /csv --stints-root /data/stints --output /data [--once]

Loop:
- the season in progress (March to mid-November): its six files every hour,
  using FanGraphs' live split (today's games included);
- otherwise: the latest season once a day (a new season appears on its own);
- on the 2nd of each month: every season again, to pick up FanGraphs'
  recalculations (WAR, park factors, wOBA constants);
- Baseball-Reference's daily WAR files (bWAR) once a day, downloaded only when
  they changed;
- once a week: headshots kept on this server (pipeline/headshots.py: MLB's, ESPN's while MLB
  withholds them), then Commons photos for players with neither (pipeline/photos.py);
- once a week: awards, All-Star selections and the Hall of Fame (pipeline/honors.py);
- once a week: salaries, current contracts and transactions (pipeline/ledger.py);
- a rebuild whenever a file changed, or when the database is missing or
  older than the code's schema.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sqlite3
import time
from pathlib import Path

from . import build, bwar, fetch, headshots, honors, ledger, photos, savant

log = logging.getLogger("updater")


def db_schema(output: Path):
    try:
        con = sqlite3.connect(f"file:{output / 'baseball.sqlite'}?mode=ro", uri=True)
        value = con.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
        con.close()
        return json.loads(value[0]) if value else None
    except sqlite3.Error:
        return None


def state_file(output: Path) -> Path:
    return output / "updater-state.json"


def load_state(output: Path) -> dict:
    try:
        return json.loads(state_file(output).read_text())
    except (OSError, ValueError):
        return {}


def save_state(output: Path, state: dict) -> None:
    tmp = state_file(output).with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(state_file(output))


def cycle(csv_root: Path, stints_root: Path, output: Path, now: dt.datetime | None = None,
          delay: float = 2.0) -> dict:
    now = now or dt.datetime.now()
    state = load_state(output)
    year = now.year
    changed = {}
    month_key = now.strftime("%Y-%m")
    if now.day >= 2 and state.get("full_refresh") != month_key:
        log.info("monthly refresh of every season")
        changed.update(fetch.run(csv_root, stints_root, 1871, year, force=True, delay=delay))
        state["full_refresh"] = month_key
    else:
        changed.update(fetch.run(csv_root, stints_root, year - 1 if now.month < 3 else year, year,
                                 force=True, delay=delay))
    # Baseball-Reference's WAR files, at most once a day (a 304 when unchanged).
    today = now.strftime("%Y-%m-%d")
    if state.get("bwar_checked") != today:
        try:
            if bwar.fetch(output / "bwar"):
                changed["bwar"] = ["war_daily"]
            state["bwar_checked"] = today
        except Exception:   # never let a second source stop the FanGraphs refresh
            log.exception("bWAR download failed; keeping the previous files")
    # Baseball Savant's season CSVs: the current season when stale, every season monthly.
    if state.get("savant_checked") != today:
        try:
            if savant.fetch(output / "savant", now=now):
                changed["savant"] = ["season csv"]
            state["savant_checked"] = today
        except Exception:
            log.exception("Savant download failed; keeping the previous files")
    # Headshots, then Commons photos for players with none, once a week (matched against the
    # database's players, so a new player waits for the next week's check).
    week = now.strftime("%G-W%V")
    if state.get("photos_checked") != week:
        try:
            if headshots.fetch(output / "photos", output / "baseball.sqlite"):
                changed["photos"] = ["heads.json"]
        except Exception:
            log.exception("headshot check failed; keeping the previous headshots")
        try:
            if photos.fetch(output / "photos", output / "baseball.sqlite", output / "bwar"):
                changed["photos"] = ["photos.json"]
            if not photos.pending(output / "photos"):    # rate-limited: go on next cycle
                state["photos_checked"] = week
        except Exception:
            log.exception("photo check failed; keeping the previous photos")
    need = bool(changed) or db_schema(output) != build.SCHEMA_VERSION
    if need:
        log.info("rebuilding (changed: %s)", {k: len(v) for k, v in changed.items()} or "schema")
        summary = build.build(csv_root, stints_root, output)
        state["last_build"] = {"at": now.isoformat(timespec="seconds"), **summary}
    # Awards and the Hall of Fame (pipeline/honors.py), once a week and after the build, so this
    # week's new players are matched. A failed check waits for tomorrow.
    if (state.get("honors_checked") != week or not (output / honors.FILE).exists()) and state.get("honors_tried") != today:
        state["honors_tried"] = today
        try:
            honors.fetch(output)
            state["honors_checked"] = week
        except Exception:
            log.exception("honors check failed; keeping the previous honors.json")
    # Salaries, contracts and transactions (pipeline/ledger.py), once a week and after the build
    # for the same reason. What it has already fetched is kept, so a failed try costs little.
    if (state.get("ledger_checked") != week or not (output / ledger.FILE).exists()) and state.get("ledger_tried") != today:
        state["ledger_tried"] = today
        try:
            report = ledger.build(output)
            state["ledger_checked"] = week
            log.info("ledger: %s", report)
        except Exception:
            log.exception("ledger build failed; keeping the previous ledger.sqlite")
    state["last_check"] = now.isoformat(timespec="seconds")
    save_state(output, state)
    return changed


def wait_seconds(now: dt.datetime) -> int:
    in_season = fetch.in_progress(now.year, now.date())
    return 3600 if in_season else 86400


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--csv-root", type=Path, required=True)
    p.add_argument("--stints-root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--once", action="store_true")
    a = p.parse_args(argv)
    if db_schema(a.output) != build.SCHEMA_VERSION:
        try:
            bwar.fetch(a.output / "bwar")
        except Exception:
            log.exception("bWAR download failed; building without it")
        try:     # the previous database's players are enough to match the photos
            headshots.fetch(a.output / "photos", a.output / "baseball.sqlite")
        except Exception:
            log.exception("headshot check failed; building without new headshots")
        try:
            photos.fetch(a.output / "photos", a.output / "baseball.sqlite", a.output / "bwar")
        except Exception:
            log.exception("photo check failed; building without new photos")
        build.build(a.csv_root, a.stints_root, a.output)
    while True:
        try:
            cycle(a.csv_root, a.stints_root, a.output)
        except Exception:
            log.exception("update cycle failed; will retry")
        if a.once:
            return
        time.sleep(wait_seconds(dt.datetime.now()))


if __name__ == "__main__":
    main()
