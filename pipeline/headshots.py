"""Player headshots kept on this server (/data/photos/heads), so a page never asks MLB for one.

MLB's image server (img.mlbstatic.com) has a headshot for most players since about 2010. During
the lockout that began on 2026-12-02 it answers every player on a 40-man roster with one
placeholder (a white home plate on navy: HTTP 200, the same bytes for every id), as MLB.com pulled
players' photos in the 2021-22 lockout. Pages that asked MLB each time showed that placeholder
(Michael Soroka, Aaron Judge, all 40 Yankees on 2026-12-05). So:

1. Every player in the database with an MLBAM id: MLB's headshot at 192 px wide (the player
   page's 88x132 frame at 2x), asked without MLB's default image, so a player MLB has none of
   answers 404.
2. Each answer is kept under its content (heads/<sha1, 16 hex>.<ext>). Bytes shared by
   PLACEHOLDER_AT or more players are a placeholder: never anyone's photo, and remembered in
   heads.json so a later lone answer is recognised. A kept photo is replaced only by a different
   real photo (a new photo day), never by a placeholder, a 404 or an error.
3. A player MLB withholds (the placeholder) and has no kept photo gets ESPN's headshot, matched
   by id only: the Smart Fantasy Baseball id map (MLBID -> ESPNID) and Wikidata (P3541 MLBAM,
   P3571 ESPN). An id the two disagree on, or one ESPN id for two players, is left out. ESPN's
   resizer crops the photo to the 176x264 frame; it is kept as WebP (about 7 KB).
4. Asked again: an MLB photo after 28 days for a player in the latest season (photo day comes
   each spring), 180 otherwise; a placeholder after 7 (the lockout ends); a 404 after 7 in the
   latest season, 90 otherwise (about 12,000 retired players, whose answer does not change).
   ESPN: a photo after 60 days, a miss after 28, at once when his id changes.
5. build.py reads chosen() into the photos table as /heads/<file>; the site serves the files
   (web/__init__.py). Commons photos (pipeline/photos.py) are for players with neither.

    python -m pipeline.headshots --root /data/photos --db /data/baseball.sqlite
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import io
import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger("headshots")

# No "python-requests" in it: the SFBB id map's server answers that with 406 (2026-12-05).
USER_AGENT = "BaseballAsirDev/1.0 (https://baseball.asir.dev/; player headshots, weekly)"
MLB_URL = "https://img.mlbstatic.com/mlb-photos/image/upload/w_192,q_auto:best/v1/people/{}/headshot/67/current"
ESPN_URL = ("https://a.espncdn.com/combiner/i?img=/i/headshots/mlb/players/full/{}.png"
            "&w=176&h=264&scale=crop")
SFBB_MAP = "https://www.smartfantasybaseball.com/PLAYERIDMAPCSV"
SPARQL = "https://query.wikidata.org/sparql"
ESPN_QUERY = "SELECT ?mlb ?espn WHERE { ?item wdt:P3541 ?mlb ; wdt:P3571 ?espn . }"
PLACEHOLDER_AT = 3
MLB_RECHECK = {200: 180, 404: 90, "p": 7}       # days
MLB_RECHECK_CURRENT = {200: 28, 404: 7, "p": 7}
ESPN_RECHECK = {200: 60, 404: 28}
TIMEOUT = (10, 30)
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
NAME = re.compile(r"[0-9a-f]{16}\.(png|jpg|webp)")


# ---------- the store ----------

def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _save(path: Path, value) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, separators=(",", ":"), sort_keys=True))
    tmp.replace(path)


def keep(folder: Path, body: bytes, ext: str) -> str:
    """Write bytes under their content; the same bytes twice are one file. -> file name."""
    name = f"{hashlib.sha1(body).hexdigest()[:16]}.{ext}"
    path = folder / name
    if not path.exists():                       # one name per thread: two may write the same bytes
        tmp = folder / f"{name}.{threading.get_ident()}.tmp"
        tmp.write_bytes(body)
        tmp.replace(path)
    return name


def digest(name: str | None) -> str | None:
    return name.split(".", 1)[0] if name else None


def chosen(root: Path | None) -> dict:
    """{mlbam: (source, file)} for every player with a kept headshot: MLB's, else ESPN's."""
    if root is None:
        return {}
    out = {}
    for m, e in (_load(root / "heads.json").get("players") or {}).items():
        if e.get("f"):
            out[int(m)] = ("MLB", e["f"])
        elif e.get("e"):
            out[int(m)] = ("ESPN", e["e"])
    return out


def _due(seen: dict | None, key: str, when: str, table: dict, today: dt.date) -> bool:
    if not seen or seen.get(key) is None or not seen.get(when):
        return True
    return (today - dt.date.fromisoformat(seen[when])).days >= table[seen[key]]


# ---------- network ----------

def _session(session=None):
    import requests
    from requests.adapters import HTTPAdapter
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=32)   # 16 workers at once
        session.mount("https://", adapter)
    session.headers["User-Agent"] = USER_AGENT
    return session


def _get(session, url: str):
    """(status, body, content type); status None after three failed tries."""
    for attempt in range(3):
        try:
            response = session.get(url, timeout=TIMEOUT)
            if response.status_code in (200, 404):
                kind = (response.headers.get("content-type") or "").split(";")[0].strip()
                return response.status_code, response.content if response.status_code == 200 else b"", kind
        except Exception:
            pass
        time.sleep(1 + attempt)
    return None, b"", ""


def espn_ids(session) -> dict:
    """{mlbam: ESPN id} from the SFBB id map and Wikidata, unambiguous both ways."""
    found: dict = collections.defaultdict(set)
    sources = 0
    try:
        response = session.get(SFBB_MAP, timeout=(15, 120))
        response.raise_for_status()
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig", "replace"))))
        for r in rows:
            m, e = (r.get("MLBID") or "").strip(), (r.get("ESPNID") or "").strip()
            if m.isdigit() and e.isdigit():
                found[int(m)].add(e)
        sources += 1
        log.info("headshots: SFBB id map, %d rows", len(rows))
    except Exception:
        log.exception("headshots: SFBB id map failed")
    try:
        response = session.post(SPARQL, data={"query": ESPN_QUERY, "format": "json"},
                                headers={"Accept": "application/sparql-results+json"}, timeout=(15, 120))
        response.raise_for_status()
        rows = response.json()["results"]["bindings"]
        for r in rows:
            m, e = r["mlb"]["value"].strip(), r["espn"]["value"].strip()
            if m.isdigit() and e.isdigit():
                found[int(m)].add(e)
        sources += 1
        log.info("headshots: Wikidata, %d MLBAM-ESPN pairs", len(rows))
    except Exception:
        log.exception("headshots: Wikidata ESPN ids failed")
    if not sources:
        raise ValueError("no ESPN id source answered")
    one = {m: next(iter(ids)) for m, ids in found.items() if len(ids) == 1}
    used = collections.Counter(one.values())
    return {m: e for m, e in one.items() if used[e] == 1}


def webp(body: bytes) -> bytes:
    from PIL import Image          # the updater's image has Pillow; the site never imports this
    with Image.open(io.BytesIO(body)) as image:
        image = image.convert("RGBA")
        out = io.BytesIO()
        image.save(out, "WEBP", quality=82, method=4)     # method 6: 1.7 s a photo here for 5% less
        return out.getvalue()


# ---------- the run ----------

def _players(db: Path) -> tuple[list[int], set]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT mlbam, last FROM players WHERE mlbam IS NOT NULL").fetchall()
    finally:
        con.close()
    latest = max((r[1] or 0 for r in rows), default=0)
    return sorted({int(r[0]) for r in rows}), {int(r[0]) for r in rows if r[1] == latest}


def fetch(root: Path, db: Path, session=None, now: dt.datetime | None = None, workers: int = 16,
          espn_map=None) -> bool:
    """Refresh heads.json and the files under root/heads. True if any player's headshot changed."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()
    if not db.exists():
        log.info("headshots: no database yet")
        return False
    folder = root / "heads"
    folder.mkdir(parents=True, exist_ok=True)
    session = _session(session)
    before = chosen(root)
    state = _load(root / "heads.json")
    players: dict = state.get("players") or {}
    placeholders = set(state.get("placeholders") or ())
    ids, current = _players(db)

    # 1-2. MLB.
    table = lambda m: MLB_RECHECK_CURRENT if m in current else MLB_RECHECK
    ask = [m for m in ids if _due(players.get(str(m)), "s", "t", table(m), today)]
    answers: dict = {}
    if ask:
        log.info("headshots: asking MLB about %d players", len(ask))

        def one(m):
            status, body, kind = _get(session, MLB_URL.format(m))
            if status == 200 and body and kind in EXT:
                return m, 200, keep(folder, body, EXT[kind])
            return m, (404 if status == 404 else None), None

        with cf.ThreadPoolExecutor(workers) as pool:
            for m, status, name in pool.map(one, ask):
                answers[m] = (status, name)
    # The same bytes for several players (this run's answers and every kept photo) is a placeholder.
    count: collections.Counter = collections.Counter(
        name.split(".", 1)[0] for status, name in answers.values() if status == 200 and name)
    for m, e in players.items():
        if e.get("f") and int(m) not in answers:
            count[e["f"].split(".", 1)[0]] += 1
    placeholders |= {d for d, n in count.items() if n >= PLACEHOLDER_AT}
    for m, (status, name) in answers.items():
        e = players.setdefault(str(m), {})
        if status is None:
            continue                                   # no answer: asked again next run
        e["t"] = today.isoformat()
        if status == 200 and digest(name) not in placeholders:
            e["s"], e["f"] = 200, name
        elif status == 200:
            e["s"] = "p"
        else:
            e["s"] = 404
    for e in players.values():                         # a photo found out later to be a placeholder
        if digest(e.get("f")) in placeholders:
            e.pop("f")
    for d in placeholders:
        for path in folder.glob(f"{d}.*"):
            path.unlink(missing_ok=True)
    _save(root / "heads.json", {**state, "players": players, "placeholders": sorted(placeholders)})  # MLB's answers kept even if ESPN fails

    # 3. ESPN for the players MLB withholds.
    withheld = [m for m in ids if (players.get(str(m)) or {}).get("s") == "p" and not players[str(m)].get("f")]
    due = [m for m in withheld if _due(players[str(m)], "es", "et", ESPN_RECHECK, today)]
    mapping = None
    if due:
        try:
            mapping = espn_map if espn_map is not None else espn_ids(session)
        except Exception:
            log.exception("headshots: no ESPN ids this run")
    if mapping is not None:
        # Also at once: a player whose ESPN id is new or changed.
        due = sorted(set(due) | {m for m in withheld if mapping.get(m) and players[str(m)].get("eid") != mapping[m]})
        asked = [m for m in due if mapping.get(m)]
        log.info("headshots: %d players withheld by MLB, asking ESPN about %d", len(withheld), len(asked))

        def espn(m):
            status, body, kind = _get(session, ESPN_URL.format(mapping[m]))
            if status == 200 and body and kind.startswith("image/"):
                return m, 200, hashlib.sha1(body).hexdigest()[:16], body
            return m, (404 if status == 404 else None), None, None

        got = []
        with cf.ThreadPoolExecutor(max(1, workers // 2)) as pool:
            got = list(pool.map(espn, asked))
        same = collections.Counter(h for _, status, h, _ in got if status == 200)
        for m, status, h, body in got:
            e = players[str(m)]
            if status is None:
                continue
            e["eid"], e["et"] = mapping[m], today.isoformat()
            if status == 200 and body and same[h] < PLACEHOLDER_AT:
                try:
                    e["e"], e["es"] = keep(folder, webp(body), "webp"), 200
                except Exception:
                    log.exception("headshots: ESPN photo for %s unreadable", m)
            else:
                e["es"] = 404
        for m in due:
            if not mapping.get(m):
                players[str(m)]["et"], players[str(m)]["es"] = today.isoformat(), 404
                players[str(m)].pop("eid", None)

    after = {int(m): (("MLB", e["f"]) if e.get("f") else ("ESPN", e["e"]))
             for m, e in players.items() if e.get("f") or e.get("e")}
    status_count = collections.Counter(str(e.get("s")) for e in players.values())
    _save(root / "heads.json", {"at": now.isoformat(timespec="seconds"), "players": players,
                                "placeholders": sorted(placeholders),
                                "counts": {"players": len(ids), "mlb": sum(1 for s, _ in after.values() if s == "MLB"),
                                           "espn": sum(1 for s, _ in after.values() if s == "ESPN"),
                                           "withheld": len(withheld), "mlb_answers": dict(status_count)}})
    log.info("headshots: %d players, %d MLB photos, %d ESPN photos, %d withheld by MLB, placeholders %s",
             len(ids), sum(1 for s, _ in after.values() if s == "MLB"),
             sum(1 for s, _ in after.values() if s == "ESPN"), len(withheld), sorted(placeholders))
    return after != before


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--db", type=Path, required=True)
    a = p.parse_args(argv)
    print("changed" if fetch(a.root, a.db) else "unchanged")


if __name__ == "__main__":
    main()
