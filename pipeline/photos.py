"""Player photos from Wikimedia Commons, for players MLB has no headshot of.

The player page asks MLB's image server (img.mlbstatic.com) for a headshot by MLBAM id.
MLB has none for most players who retired before about 2010 (Matt Stairs, 1992-2011, among
them): asked without a default it answers 404, asked with one (as the page does) it sends its
generic silhouette. For those players this module finds a freely licensed photo on Wikimedia
Commons, so the page can show it with the credit its license asks for.

1. Wikidata (SPARQL): every item with an image (P18) and an MLBAM (P3541), FanGraphs (P3574)
   or Baseball-Reference (P1825) id.
2. Match to the database's players by id only, never by name: MLBAM id, FanGraphs id (the
   site's pid), Baseball-Reference id through the bWAR files' mlb_ID -> player_ID. A player
   with two candidate items, or an item two players match, is left out: no photo rather than
   a namesake's. So is a file two items link to (a team or family photo), a file whose name
   and Commons description both lack his surname (Wikidata's image is sometimes another
   player's: Jeff Schneider's was "Cal Ripken Jr. in 1993.jpg"), and an uncropped file whose
   name joins two people ("Joe Cobb and Ty Cobb.jpeg").
3. Ask MLB for each matched player's headshot without the default (HEAD). 404: MLB has none.
   Kept in mlb.json: a photo is asked again after 180 days, a 404 after 28 (7 for players in
   the latest season, whose headshots MLB adds during the year).
4. Commons (imageinfo + extmetadata) for those players' files: size, type, artist, license.
   Of several files the most portrait one wins (the frame is 2:3); the thumbnail is the
   smallest standard width (Commons refuses others: 192px answers 400, and hotlinked
   originals 429) that fills an 88x132 frame at 2x. Kept in commons.json, asked again after 60 days. One request a
   second; when Commons rate-limits, what came is kept and "pending" says how many files
   the next cycle still has to ask about.
5. photos.json: {pid: {url, page, artist, license, license_url}}, read by build.py into the
   photos table.

    python -m pipeline.photos --root /data/photos --db /data/baseball.sqlite --bwar /data/bwar
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import gzip
import html
import json
import logging
import math
import re
import sqlite3
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote

log = logging.getLogger("photos")

# Wikimedia's 2026 API limits: 10 requests a minute without contact details in the User-Agent,
# 200 with them (mediawiki.org/wiki/Wikimedia_APIs/Rate_limits). One request at a time here.
USER_AGENT = "BaseballAsirDev/1.0 (https://baseball.asir.dev/; player photos, weekly) python-requests"
PAUSE = 1.0                           # seconds between Commons requests
TIMEOUT = (15, 120)
SPARQL = "https://query.wikidata.org/sparql"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
MLB_HEADSHOT = ("https://img.mlbstatic.com/mlb-photos/image/upload/w_192,q_auto:best/v1/people/"
                "{}/headshot/67/current")
QUERY = """SELECT ?item ?mlb ?fg ?br ?pic WHERE {
  ?item wdt:P18 ?pic .
  { ?item wdt:P3541 ?mlb } UNION { ?item wdt:P3574 ?fg } UNION { ?item wdt:P1825 ?br }
}"""
STEPS = (120, 250, 330, 500, 960)     # Commons' standard thumbnail widths (w.wiki/GHai)
ASKED = 250                           # the width the imageinfo request asks for
FRAME = (176, 264)                    # the player page's 88x132 photo at 2x
SHOWN = {"image/jpeg", "image/png", "image/webp", "image/gif"}   # thumbnails in the same format
THUMBED = SHOWN | {"image/tiff"}                                # Commons makes JPEG thumbnails
MLB_RECHECK = {200: 180, 404: 28}     # days
MLB_RECHECK_CURRENT = 7
COMMONS_RECHECK = 60
FILES = ("war_daily_bat.txt.gz", "war_daily_pitch.txt.gz")


# ---------- matching ----------

def fangraphs_id(value: str) -> str | None:
    """'1384' -> '1384'; Wikidata has a few with a query string glued on ('10261&position=P')."""
    m = re.match(r"\d+", value or "")
    return m.group(0) if m else None


def file_title(pic: str) -> str:
    """http://commons.wikimedia.org/wiki/Special:FilePath/Matt%20Stairs.jpg -> File:Matt Stairs.jpg"""
    return "File:" + unquote(pic.rsplit("/", 1)[-1]).replace("_", " ")


def items_from_sparql(bindings: list[dict]) -> dict:
    """SPARQL rows -> {Q-id: {"mlb": set, "fg": set, "br": set, "files": set}}."""
    items: dict = {}
    for r in bindings:
        it = items.setdefault(r["item"]["value"].rsplit("/", 1)[-1],
                              {"mlb": set(), "fg": set(), "br": set(), "files": set()})
        if "mlb" in r:
            it["mlb"].add(r["mlb"]["value"].strip())
        if "fg" in r and fangraphs_id(r["fg"]["value"]):
            it["fg"].add(fangraphs_id(r["fg"]["value"]))
        if "br" in r:
            it["br"].add(r["br"]["value"].rsplit("/", 1)[-1])    # stored as 's/stairma01'
        it["files"].add(file_title(r["pic"]["value"]))
    return items


def br_ids(bwar_root: Path | None) -> dict:
    """MLBAM id -> Baseball-Reference ids, from the bWAR files (pipeline/bwar.py)."""
    out: dict = {}
    for name in FILES:
        path = bwar_root / name if bwar_root else None
        if not path or not path.exists():
            continue
        with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
            for r in csv.DictReader(handle):
                m = r.get("mlb_ID")
                if m and m != "NULL":
                    out.setdefault(m, set()).add(r["player_ID"])
    return out


def match(players: list[tuple], items: dict, br_of: dict) -> dict:
    """players [(pid, mlbam)] -> {pid: Q-id}, ids only, unambiguous both ways."""
    index = {"mlb": {}, "fg": {}, "br": {}}
    for q, it in items.items():
        for kind in index:
            for value in it[kind]:
                index[kind].setdefault(value, set()).add(q)
    found = {}
    for pid, mlbam in players:
        qs = set(index["fg"].get(str(pid), ()))
        if mlbam:
            qs |= index["mlb"].get(str(mlbam), set())
            for br in br_of.get(str(mlbam), ()):
                qs |= index["br"].get(br, set())
        if len(qs) == 1:
            found[pid] = next(iter(qs))
    used: dict = {}
    for pid, q in found.items():
        used.setdefault(q, []).append(pid)
    return {pid: q for pid, q in found.items() if len(used[q]) == 1}


# ---------- checking a file against the player ----------

SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in text if not unicodedata.combining(c)).lower())


def surname(name: str) -> str:
    words = [w for w in (name or "").split() if _fold(w) and _fold(w) not in SUFFIXES]
    return _fold(words[-1]) if words else ""


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text or "")
    return [w for w in re.split(r"[^a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)).lower()) if w]


AND_NAME = re.compile(r"\band\s+[A-Z][a-z]")      # "and Rod Barajas", not "baseball and basketball"


def described_as_him(description: str, name: str) -> bool:
    """The Commons description is about him: his surname among its first 8 words, as a word (or
    two run together: "Mc Cormick"), never inside one ("Ott" in "Scott"), and nothing in it
    naming others ("Left to right: Geoff Geary, Pete LaForest and Rod Barajas", "Bert Bell
    (left)", "... while Juan Castro leads off"). Checked on 2026-12-03: misspelt file names
    ("Mike magante.jpg"), Japanese file names and card scans pass; a photo of Chih-Hsien Chiang
    whose description quotes Chris Gwynn about him does not."""
    last, words = surname(name), _words(description)[:8]
    if not last or not (last in words or any(a + b == last for a, b in zip(words, words[1:]))):
        return False
    text = description or ""
    return not (re.search(r"\((left|right|center|centre)\b|left to right|from left|pictured are|\bwhile\b"
                          r"|\balongside\b", text, re.I) or AND_NAME.search(text))


def names_him(title: str, name: str) -> bool:
    """The file's name has his surname. Wikidata's image is sometimes someone else's (Jeff
    Schneider's item showed "Cal Ripken Jr. in 1993.jpg", Red Badgro's "Red Grange 1925.jpg")
    or a team photo ("1981 New York Mets 4x5 Photos.jpg"). Of 7,278 photos on 2026-12-03,
    151 failed: those, misspellings ("Greg Goosen.jpg") and Japanese file names. All are left out."""
    last = surname(name)
    return bool(last) and last in _fold(title)


def several_people(title: str) -> bool:
    """'Joe Cobb and Ty Cobb.jpeg', 'Tinsley and Griffey.jpg', '... team photo with ...': the 2:3
    crop could show the other man. A file marked as a crop was cut to one of them: kept."""
    if re.search(r"crop", title, re.I):
        return False
    return bool(re.search(r"\s(and|vs\.?|versus)\s|\s&\s|\+|team (photo|picture)", title, re.I))


# ---------- choosing a file ----------

def credit(artist_html: str | None) -> str:
    """Commons' Artist field (HTML) as plain text."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", artist_html or ""))
    text = re.sub(r"\s+", " ", text).strip(" ,;")
    if not text or (re.search(r"\bunknown\b", text, re.I) and len(text) < 60):
        return "Unknown author"
    return text


def plain(url: str | None) -> str:
    """The address without the utm_ tracking query the API now adds."""
    return (url or "").split("?", 1)[0]


def thumbnail(info: dict) -> str | None:
    """The smallest standard-width thumbnail that fills the frame once cropped to 2:3.

    Always a thumbnail, never the original: Wikimedia answers hotlinked originals and
    non-standard widths with 429 ("use thumbnail images in sizes listed on w.wiki/GHai"),
    and a standard width at or just above a small original's is served (250 px of a 239 px
    file). A small file is asked for at the step just above its own width, not enlarged further."""
    w, h, mime = info.get("width") or 0, info.get("height") or 0, info.get("mime")
    if not w or not h or mime not in THUMBED or min(w, h) < 100:
        return None
    need = max(FRAME[0], math.ceil(FRAME[1] * w / h))
    step = next((s for s in STEPS if s >= min(need, w)), STEPS[-1])
    thumb = plain(info.get("thumburl"))
    if f"/{ASKED}px-" in thumb:          # the API's own address, asked at 250 px
        return thumb.replace(f"/{ASKED}px-", f"/{step}px-", 1)
    # A file no wider than 250 px: the API gave its original. Same layout for JPEG, PNG, GIF.
    m = re.match(r"https://upload\.wikimedia\.org/wikipedia/commons/(\w/\w\w/([^/]+))$", plain(info.get("url")))
    if not m or mime not in SHOWN or mime == "image/webp":
        return None
    return f"https://thumb.wikimedia.org/wikipedia/commons/thumb/{m.group(1)}/{step}px-{m.group(2)}"


def pick(files: list[dict | None]) -> dict | None:
    """Of an item's files, the one nearest a 2:3 portrait (then the largest)."""
    usable = [f for f in files if f and thumbnail(f) and f.get("license")]
    if not usable:
        return None
    return min(usable, key=lambda f: (abs(math.log(f["height"] / f["width"] / 1.5)), -f["width"] * f["height"]))


def entry(info: dict) -> dict:
    return {"url": thumbnail(info), "page": info["page"], "artist": info["artist"],
            "license": info["license"], "license_url": info.get("license_url") or ""}


# ---------- network ----------

def _session(session=None):
    import requests
    session = session or requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return session


def wikidata(session) -> list[dict]:
    response = session.post(SPARQL, data={"query": QUERY, "format": "json"},
                            headers={"Accept": "application/sparql-results+json"}, timeout=TIMEOUT)
    response.raise_for_status()
    rows = response.json()["results"]["bindings"]
    if len(rows) < 1000:
        raise ValueError(f"Wikidata: only {len(rows)} rows")
    return rows


def mlb_status(session, mlbam: int) -> int | None:
    for attempt in range(3):
        try:
            response = session.head(MLB_HEADSHOT.format(mlbam), timeout=(10, 20), allow_redirects=True)
            if response.status_code in (200, 404):
                return response.status_code
        except Exception:
            pass
        time.sleep(1 + attempt)
    return None


def commons_info(session, titles: list[str]) -> dict:
    """{title: info} for up to 50 files; a missing file maps to None."""
    params = {"action": "query", "format": "json", "formatversion": 2, "prop": "imageinfo",
              "iiprop": "url|size|mime|extmetadata", "iiurlwidth": ASKED, "maxlag": 5,
              "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl|ImageDescription",
              "titles": "|".join(titles)}
    body: dict = {}
    problem = None
    for attempt in range(4):
        wait = 5 * (attempt + 1)              # maxlag or a busy server
        try:   # POST: 50 long file names make too long an address
            response = session.post(COMMONS_API, data=params, timeout=TIMEOUT)
            body = response.json() if response.ok else {}
            problem = body.get("error") if response.ok else f"HTTP {response.status_code}"
            if response.status_code == 429:
                retry = str((getattr(response, "headers", None) or {}).get("Retry-After") or "")
                wait = min(int(retry) if retry.isdigit() else 60, 300)
        except Exception as error:
            problem = repr(error)
        if not problem:
            break
        time.sleep(wait)
    else:
        raise ValueError(f"Commons: {problem}")
    names = {t: t for t in titles}
    for n in body.get("query", {}).get("normalized", []):
        names[n["to"]] = n["from"]
    out: dict = {t: None for t in titles}
    for page in body.get("query", {}).get("pages", []):
        ii = (page.get("imageinfo") or [None])[0]
        if not ii:
            continue
        meta = ii.get("extmetadata") or {}
        value = lambda k: (meta.get(k) or {}).get("value")
        out[names.get(page["title"]) or page["title"]] = {
            "url": ii.get("url"), "thumburl": ii.get("thumburl"), "width": ii.get("width"),
            "height": ii.get("height"), "mime": ii.get("mime"), "page": ii.get("descriptionurl"),
            "artist": credit(value("Artist")), "license": html.unescape(value("LicenseShortName") or "").strip(),
            "license_url": value("LicenseUrl") or "",
            "desc": re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value("ImageDescription") or ""))).strip()[:500]}
    return out


# ---------- the run ----------

def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _save(path: Path, value) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, separators=(",", ":"), sort_keys=True))
    tmp.replace(path)


def _players(db: Path) -> tuple[list[tuple], set, dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT pid, mlbam, last, name FROM players").fetchall()
    finally:
        con.close()
    latest = max((r[2] or 0 for r in rows), default=0)
    return [(r[0], r[1]) for r in rows], {r[0] for r in rows if r[2] == latest}, {r[0]: r[3] for r in rows}


def fetch(root: Path, db: Path, bwar_root: Path | None = None, session=None,
          now: dt.datetime | None = None, workers: int = 16) -> bool:
    """Refresh photos.json under root. True if it changed."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()
    if not db.exists():
        log.info("photos: no database yet")
        return False
    root.mkdir(parents=True, exist_ok=True)
    session = _session(session)
    players, current, name_of = _players(db)
    mlbam_of = dict(players)
    items = items_from_sparql(wikidata(session))
    matched = match(players, items, br_ids(bwar_root))

    # MLB first: a player with an MLB headshot keeps it.
    mlb = _load(root / "mlb.json")
    def due(pid):
        seen = mlb.get(str(mlbam_of[pid]))
        if not seen:
            return True
        days = MLB_RECHECK_CURRENT if seen["s"] == 404 and pid in current else MLB_RECHECK[seen["s"]]
        return (today - dt.date.fromisoformat(seen["t"])).days >= days
    ask = sorted({mlbam_of[pid] for pid in matched if mlbam_of[pid] and due(pid)})
    if ask:
        log.info("photos: asking MLB about %d headshots", len(ask))
        with cf.ThreadPoolExecutor(workers) as pool:
            for m, status in zip(ask, pool.map(lambda m: mlb_status(session, m), ask)):
                if status:
                    mlb[str(m)] = {"s": status, "t": today.isoformat()}
        _save(root / "mlb.json", mlb)
    wanted = {pid: q for pid, q in matched.items()
              if not mlbam_of[pid] or (mlb.get(str(mlbam_of[pid])) or {}).get("s") == 404}

    # Commons for the files of the players MLB has no headshot of.
    commons = _load(root / "commons.json")
    titles = sorted({t for q in wanted.values() for t in items[q]["files"]})
    stale = [t for t in titles if t not in commons
             or (today - dt.date.fromisoformat(commons[t]["t"])).days >= COMMONS_RECHECK
             or (commons[t]["info"] is not None and "desc" not in commons[t]["info"])]   # cached before descriptions
    if stale:
        log.info("photos: asking Commons about %d files", len(stale))
    left = 0
    for i in range(0, len(stale), 50):
        try:
            answers = commons_info(session, stale[i:i + 50])
        except Exception:     # rate limited or down: keep what came, the next cycle goes on
            left = len(stale) - i
            log.exception("photos: Commons stopped answering; %d files left for the next cycle", left)
            break
        for title, info in answers.items():
            commons[title] = {"t": today.isoformat(), "info": info}
        _save(root / "commons.json", commons)
        time.sleep(PAUSE)

    # A file several people link to is a team or family photo: the crop could show anyone.
    linked: dict = {}
    for it in items.values():
        for t in it["files"]:
            linked[t] = linked.get(t, 0) + 1
    photos = {}
    for pid, q in wanted.items():
        name = name_of.get(pid) or ""
        files = [t for t in sorted(items[q]["files"]) if linked[t] == 1 and not several_people(t[5:])]
        info_of = lambda t: (commons.get(t) or {}).get("info")
        named = [t for t in files if names_him(t[5:], name)]
        described = [t for t in files if t not in named and described_as_him((info_of(t) or {}).get("desc") or "", name)]
        # A file named for him beats one only described as him (Gene Kingsale: his cropped portrait,
        # not a distant Dutch game photo that is more nearly 2:3).
        best = pick([info_of(t) for t in named]) or pick([info_of(t) for t in described])
        if best:
            photos[str(pid)] = entry(best)
    old = _load(root / "photos.json").get("players")
    _save(root / "photos.json", {"at": now.isoformat(timespec="seconds"), "players": photos, "pending": left,
                                 "counts": {"matched": len(matched), "mlb_missing": len(wanted),
                                            "photos": len(photos)}})
    log.info("photos: %d players matched on Wikidata, %d of them without an MLB headshot, %d photos",
             len(matched), len(wanted), len(photos))
    return photos != old


def pending(root: Path) -> int:
    """Files Commons has not been asked about yet (it rate-limited the last run)."""
    return int(_load(root / "photos.json").get("pending") or 0)


def load(root: Path | None) -> dict:
    """{pid: photo} from photos.json; {} when there is none."""
    if root is None:
        return {}
    players = _load(root / "photos.json").get("players") or {}
    return {int(pid): p for pid, p in players.items() if p.get("url")}


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--bwar", type=Path)
    a = p.parse_args(argv)
    print("changed" if fetch(a.root, a.db, a.bwar) else "unchanged")


if __name__ == "__main__":
    main()
