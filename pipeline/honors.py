"""Awards and honours -> honors.json (read by web/honors.py).

Sources:

* MLB's Stats API, one request per award:
  ``https://statsapi.mlb.com/api/v1/awards/<id>/recipients?sportId=1``. Each recipient carries
  his MLBAM id, which the database's players have too, so nobody is matched by name.
  World Series champions (from 1903), MVP, Cy Young, Rookie of the Year, All-Star selections
  (from 1933), Gold Glove, Silver Slugger, Platinum Glove, World Series, LCS and All-Star Game
  MVP, Hank Aaron Award, Reliever of the Year, All-MLB teams, Comeback Player, Roberto Clemente.
  MVP includes the awards of its day before the writers' vote began in 1931: the Chalmers Award
  (1911 to 1914) and the League Awards (1922 to 1929), as Baseball-Reference counts them.
  All-Star counts selections: two games a year were played from 1959 to 1962 and each counts.
* The Hall of Fame from Baseball-Reference's list (``/awards/hof.shtml``): the induction year and
  what each member was inducted as (Player, Manager, Pioneer/Executive, Umpire). Its player ids
  are joined to MLBAM ids through the bWAR files (pipeline/bwar.py). FanGraphs has no MLBAM id
  for a Negro Leagues player: he is matched when one database player without an id has his name
  and played in the seasons Baseball-Reference lists for him (the same first and last season
  when two share the name); otherwise he is left out and logged.
  The page is kept for 30 days (``honors/hof.shtml.gz``).

Any request that fails leaves the previous honors.json in place.

    python -m pipeline.honors --output /data
"""
from __future__ import annotations

import argparse
import csv
import gzip
import html
import json
import logging
import os
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("honors")

FILE = "honors.json"
API = "https://statsapi.mlb.com/api/v1/awards/{}/recipients?sportId=1"
HOF_URL = "https://www.baseball-reference.com/awards/hof.shtml"
HOF_FILE = "hof.shtml.gz"
HOF_MAX_AGE = 30 * 24 * 3600
USER_AGENT = "baseball.asir.dev (personal stats site; awards lists, once a week)"
BROWSER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                 "Chrome/131.0 Safari/537.36")
TIMEOUT = (15, 90)
BWAR_FILES = ("war_daily_bat.txt.gz", "war_daily_pitch.txt.gz")

# MLB Stats API award id -> the kind it counts toward.
AWARDS = {
    "WSCHAMP": "ws",
    "ALMVP": "mvp", "NLMVP": "mvp", "ALAWARD": "mvp", "NLAWARD": "mvp", "ALCHALM": "mvp", "NLCHALM": "mvp",
    "ALCY": "cy", "NLCY": "cy", "MLBCY": "cy",
    "ALROY": "roy", "NLROY": "roy", "MLBROY": "roy",
    "ALAS": "allstar", "NLAS": "allstar",
    "ALGG": "gg", "NLGG": "gg", "MLGG": "gg",
    "ALSS": "ss", "NLSS": "ss",
    "ALPG": "pg", "NLPG": "pg",
    "WSMVP": "wsmvp", "ALCSMVP": "lcsmvp", "NLCSMVP": "lcsmvp", "ASMVP": "asmvp",
    "ALHAA": "haa", "NLHAA": "haa",
    "ALREL": "rel", "NLREL": "rel",
    "MLBAFIRST": "allmlb1", "MLBSECOND": "allmlb2",
    "ALCPOY": "cpoy", "NLCPOY": "cpoy",
    "MLBRC": "rc",
}

KINDS = [
    {"key": "ws", "label": "World Series champion", "board": "WS titles", "about": "World Series championships"},
    {"key": "mvp", "label": "MVP", "board": "MVP", "about": "Most Valuable Player",
     "note": "Includes the Chalmers Award (1911 to 1914) and the League Awards (1922 to 1929), the MVP awards of their day."},
    {"key": "cy", "label": "Cy Young Award", "board": "Cy Young", "about": "Cy Young Awards"},
    {"key": "roy", "label": "Rookie of the Year"},
    {"key": "allstar", "label": "All-Star", "board": "All-Star", "about": "All-Star selections",
     "note": "Selections: two games a year were played from 1959 to 1962 and each counts."},
    {"key": "gg", "label": "Gold Glove", "board": "Gold Glove", "about": "Gold Glove Awards"},
    {"key": "ss", "label": "Silver Slugger", "board": "Silver Slugger", "about": "Silver Slugger Awards"},
    {"key": "pg", "label": "Platinum Glove"},
    {"key": "wsmvp", "label": "World Series MVP"},
    {"key": "lcsmvp", "label": "LCS MVP"},
    {"key": "asmvp", "label": "All-Star Game MVP"},
    {"key": "haa", "label": "Hank Aaron Award"},
    {"key": "rel", "label": "Reliever of the Year"},
    {"key": "allmlb", "label": "All-MLB", "parts": [["allmlb1", "First"], ["allmlb2", "Second"]]},
    {"key": "cpoy", "label": "Comeback Player of the Year"},
    {"key": "rc", "label": "Roberto Clemente Award"},
]
HALL = "National Baseball Hall of Fame"
HOF_ROLES = ("Player", "Manager", "Pioneer/Executive", "Umpire")
# Hall of Fame members FanGraphs lists under another name (Baseball-Reference id -> its name).
ALIASES = {"fostebi99": "Willie Foster"}      # Bill Foster, pitcher, 1923 to 1937


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", html.unescape(text or "")).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", text)
    return re.sub(r"[^a-z]", "", text)


# ------------------------------------------------------------------ parsing

def parse_recipients(payload: dict) -> list:
    """[(season, MLBAM id)] from one award's recipients, one entry per award given."""
    out = []
    for row in (payload or {}).get("awards") or []:
        season, player = str(row.get("season") or ""), (row.get("player") or {}).get("id")
        if season.isdigit() and player:
            out.append((int(season), int(player)))
    return out


def parse_hof(page: str) -> list:
    """[{"id": Baseball-Reference id, "name", "year", "as"}] from the Hall of Fame list."""
    start = page.find('id="hof"')
    body = page[page.find("<tbody", start):page.find("</tbody>", start)] if start >= 0 else ""
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
        year = re.search(r'data-stat="year_ID"[^>]*>(?:<a[^>]*>)?(\d{4})', row)
        who = re.search(r'data-append-csv="([^"]+)"[^>]*data-stat="player"[^>]*>(.*?)</td>', row, re.S)
        role = re.search(r'data-stat="category_hof"[^>]*>(.*?)</td>', row, re.S)
        if not (year and who and role):
            continue
        role_text = html.unescape(re.sub(r"<[^>]+>", "", role.group(1))).strip()
        if role_text not in HOF_ROLES:
            continue
        out.append({"id": who.group(1), "name": html.unescape(re.sub(r"<[^>]+>", "", who.group(2))).strip(),
                    "year": int(year.group(1)), "as": role_text})
    return out


def bwar_people(bwar_root: Path | None) -> dict:
    """{Baseball-Reference id: {"mlbam": set, "years": set}} from the bWAR files."""
    out: dict = {}
    for name in BWAR_FILES:
        path = bwar_root / name if bwar_root else None
        if not path or not path.exists():
            continue
        with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                person = out.setdefault(row["player_ID"], {"mlbam": set(), "years": set()})
                if row.get("mlb_ID") and row["mlb_ID"] != "NULL":
                    person["mlbam"].add(int(row["mlb_ID"]))
                if (row.get("year_ID") or "").isdigit():
                    person["years"].add(int(row["year_ID"]))
    return out


def match_hall(members: list, players: list, people: dict) -> tuple[dict, list]:
    """{site id: [year, inducted as]} and a note for each member who played but was left out.
    ``players`` is [(pid, name, mlbam, first, last)]."""
    by_mlbam = {mlbam: pid for pid, _, mlbam, _, _ in players if mlbam}
    no_id: dict = {}
    for pid, name, mlbam, first, last in players:
        if not mlbam:
            no_id.setdefault(fold(name), []).append((pid, first or 0, last or 0))
    out, notes = {}, []
    for member in members:
        person = people.get(member["id"]) or {"mlbam": set(), "years": set()}
        found = sorted({by_mlbam[m] for m in person["mlbam"] if m in by_mlbam})
        if not found and person["years"]:
            # No MLBAM id in the database (Negro Leagues): the one id-less player of that name
            # who played in the seasons Baseball-Reference lists for him.
            same = no_id.get(fold(ALIASES.get(member["id"]) or member["name"]), [])
            span = (min(person["years"]), max(person["years"]))
            found = [pid for pid, first, last in same if (first, last) == span]
            if len(found) != 1:
                found = [pid for pid, first, last in same if any(first <= year <= last for year in person["years"])]
        if len(found) == 1:
            entry = [member["year"], member["as"]]
            old = out.get(found[0])
            if old is None or (entry[1] != "Player", entry[0]) < (old[1] != "Player", old[0]):
                out[found[0]] = entry
        elif person["years"]:
            notes.append(f"{member['id']} ({member['name']}, {member['year']}): "
                         + ("no player in the database" if not found else f"{len(found)} candidates"))
    return out, notes


# ------------------------------------------------------------------ build

def build(recipients: dict, hof_page: str, db_path: Path, bwar_root: Path | None) -> tuple[dict, dict]:
    """(honors.json's content, a report). ``recipients`` is {award id: API payload}."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        players = con.execute("SELECT pid, name, mlbam, first, last FROM players").fetchall()
    finally:
        con.close()
    by_mlbam = {mlbam: pid for pid, _, mlbam, _, _ in players if mlbam}
    out: dict = {}
    given = missed = 0
    for award, kind in AWARDS.items():
        for season, mlbam in parse_recipients(recipients.get(award) or {}):
            given += 1
            pid = by_mlbam.get(mlbam)
            if pid is None:
                missed += 1
                continue
            out.setdefault(str(pid), {}).setdefault(kind, []).append(season)
    for record in out.values():
        for years in record.values():
            years.sort()
    members = parse_hof(hof_page)
    hall, notes = match_hall(members, players, bwar_people(bwar_root))
    for pid, entry in hall.items():
        out.setdefault(str(pid), {})["hof"] = entry
    data = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "hall": HALL, "kinds": KINDS,
            "players": {pid: out[pid] for pid in sorted(out, key=int)}}
    report = {"awards": given, "not_in_database": missed, "players": len(out), "hall_members": len(members),
              "hall": len(hall), "unmatched": notes}
    return data, report


# ------------------------------------------------------------------ fetch

def _hof_page(folder: Path, session) -> str:
    path = folder / HOF_FILE
    if path.exists() and time.time() - path.stat().st_mtime < HOF_MAX_AGE:
        return gzip.decompress(path.read_bytes()).decode("utf-8", "replace")
    try:
        response = session.get(HOF_URL, headers={"User-Agent": BROWSER_AGENT}, timeout=TIMEOUT)
        response.raise_for_status()
        # The page is UTF-8 but is served without a charset, which requests reads as Latin-1:
        # "José Méndez" came out as "JosÃ© MÃ©ndez" and matched nobody.
        text = response.content.decode("utf-8", "replace")
        if not parse_hof(text):
            raise ValueError("no Hall of Fame rows in the page")
    except Exception:
        if path.exists():           # an older copy is better than none
            log.exception("Hall of Fame list not refreshed; using the copy on disk")
            return gzip.decompress(path.read_bytes()).decode("utf-8", "replace")
        raise
    folder.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(response.content))
    tmp.replace(path)
    return text


def fetch(output: Path, db_path: Path | None = None, bwar_root: Path | None = None, session=None,
          delay: float = 0.3) -> dict:
    """Download every award list and rebuild honors.json. Raises (leaving the old file) when a
    request fails or the result looks wrong."""
    import requests

    session = session or requests.Session()
    recipients = {}
    for award in AWARDS:
        response = session.get(API.format(award), headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        response.raise_for_status()
        recipients[award] = response.json()
        if not parse_recipients(recipients[award]):
            raise ValueError(f"no recipients for {award}")
        time.sleep(delay)
    hof_page = _hof_page(output / "honors", session)
    data, report = build(recipients, hof_page, db_path or output / "baseball.sqlite",
                         bwar_root if bwar_root is not None else output / "bwar")
    if report["players"] < 3000 or report["hall"] < 250:
        raise ValueError(f"honours look incomplete: {report}")
    target = output / FILE
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    os.chmod(tmp, 0o644)
    os.replace(tmp, target)
    for line in report["unmatched"]:
        log.info("honors: Hall of Fame member left out: %s", line)
    log.info("honors: %d awards, %d players, %d Hall of Fame members matched",
             report["awards"], report["players"], report["hall"])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Awards and Hall of Fame -> honors.json")
    parser.add_argument("--output", type=Path, required=True, help="the data folder (holds baseball.sqlite)")
    a = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    report = fetch(a.output)
    print(json.dumps({key: value for key, value in report.items() if key != "unmatched"}))


if __name__ == "__main__":
    main()
