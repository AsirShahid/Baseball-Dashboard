"""Salaries, current contracts and transaction history -> ledger.sqlite (read by web/ledger.py
for the player page; written by pipeline/ledgerdb.py).

Four sources, each kept in ``<output>/ledger/`` so that a finished period is never asked for twice:

* Salaries by season: the ``salary`` column of Baseball-Reference's daily WAR files, which
  pipeline/bwar.py already downloads. No request is made here. Baseball-Reference lists a salary
  for about half of all player seasons, most of them since 1985.
* Transactions before 2010: Retrosheet's transaction database (trades, sales, signings,
  releases, drafts and waiver claims back to 1873). Its rows are codes, so the sentences are
  written here. Read once: ``retrosheet.json.gz`` is built on the first run and kept. Retrosheet
  ids are matched to MLBAM and FanGraphs ids with the Chadwick Bureau's register.
* Transactions from 2010: MLB's own transaction wire (Stats API), month by month, in MLB's
  words. A month is asked for again until three weeks after it ended. The wire also carries
  injured-list moves, options and recalls; those are marked minor and the page hides them until
  asked. Draft picks from 2010 come from the Stats API's draft lists.
* Current contracts: FanGraphs' RosterResource payroll pages, one per club. Optional: when a
  page cannot be read the previous contracts stay.

    python -m pipeline.ledger --output /data            # at most once a week
    python -m pipeline.ledger --output /data --force
"""
from __future__ import annotations

import argparse
import calendar
import csv
import datetime as dt
import gzip
import io
import json
import logging
import os
import re
import sqlite3
import time
import zipfile
from pathlib import Path

from . import ledgerdb

log = logging.getLogger("ledger")

FILE = ledgerdb.FILE
FOLDER = "ledger"
MAX_AGE = 7 * 24 * 3600
WIRE_FROM = 2010                         # MLB's wire is complete from 2010; before it, Retrosheet
WIRE_SETTLES = 21                        # days after a month ends before its file is final
API = "https://statsapi.mlb.com/api/v1"
WIRE_URL = (API + "/transactions?startDate={}&endDate={}&sportId=1"
            "&fields=transactions,id,person,date,typeCode,description")
DRAFT_URL = (API + "/draft/{}?fields=drafts,rounds,picks,pickRound,pickNumber,person,id,team,name,school,"
             "draftType,description")
RETRO_ZIP = "https://www.retrosheet.org/transactions/tranDB.zip"
RETRO_NAMES = "https://www.retrosheet.org/CurrentNames.csv"
RETRO_CLUBS = "https://www.retrosheet.org/TEAMABR.TXT"
REGISTER = "https://raw.githubusercontent.com/chadwickbureau/register/master/data/people-{}.csv"
PAYROLL = "https://www.fangraphs.com/roster-resource/payroll/{}"
CLUB_PAGES = ("angels", "astros", "athletics", "blue-jays", "braves", "brewers", "cardinals", "cubs",
              "diamondbacks", "dodgers", "giants", "guardians", "mariners", "marlins", "mets", "nationals",
              "orioles", "padres", "phillies", "pirates", "rangers", "rays", "red-sox", "reds", "rockies",
              "royals", "tigers", "twins", "white-sox", "yankees")
USER_AGENT = "baseball.asir.dev (personal stats site; transactions and contracts, once a week)"
FANGRAPHS_AGENT = "baseball.asir.dev data refresh (personal site)"
TIMEOUT = (15, 180)
BWAR_FILES = ("war_daily_bat.txt.gz", "war_daily_pitch.txt.gz")

META = {
    "season_style": "year",
    "salary_note": "Each season's salary as Baseball-Reference lists it; a season it has no figure for is left out, "
                   "so the total covers only the seasons shown.",
    "salary_source": "Salaries: Baseball-Reference. Current contracts: FanGraphs RosterResource.",
    "moves_note": "Through 2009: the trades, sales, signings, releases, drafts and waiver claims in Retrosheet's "
                  "transaction file. From 2010: every move on MLB's transaction wire, in MLB's words.",
    "moves_source": "The information used here was obtained free of charge from and is copyrighted by Retrosheet. "
                    "Interested parties may contact Retrosheet at www.retrosheet.org.",
    "minor_label": "injured-list moves, options and recalls",
}


# ------------------------------------------------------------------ small helpers

def ordinal(n: int) -> str:
    n = int(n)
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def listing(items: list) -> str:
    """["a", "b", "c"] as "a, b and c"."""
    items = [item for item in items if item]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def dollars(text: str) -> str:
    """Retrosheet's "$100000" as "$100,000"; a bare "$" is cash of an unrecorded amount."""
    text = (text or "").strip()
    if text == "$":
        return "cash"
    return re.sub(r"\$(\d+)", lambda found: f"${int(found.group(1)):,}", text)


def _get(session, url: str, agent: str = USER_AGENT) -> bytes:
    response = session.get(url, headers={"User-Agent": agent}, timeout=TIMEOUT)
    response.raise_for_status()
    return response.content


def _read_json(path: Path):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, EOFError):
        return None


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as handle:
        json.dump(value, handle, separators=(",", ":"), ensure_ascii=False)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


# ------------------------------------------------------------------ salaries (Baseball-Reference)

def salaries(bwar_root: Path, con: sqlite3.Connection) -> list:
    """(pid, season, team, amount) from the WAR files' salary column.

    A traded player's salary sits on one stint; when two clubs list the same figure it is counted
    once, under the first. Baseball-Reference's club code becomes the site's by a vote of the
    players who spent that whole season with one club in both sources."""
    by_mlbam = {mlbam: pid for pid, mlbam in con.execute("SELECT pid, mlbam FROM players WHERE mlbam IS NOT NULL")}
    site_team = {}                                   # (pid, season) -> the site's club, when he had just one
    for pid, season, team in con.execute("SELECT pid, season, team FROM rows WHERE season > 0 AND team IS NOT NULL"):
        site_team.setdefault((pid, season), set()).add(team)
    stints: dict = {}                                # (pid, season) -> {(stint, club)}
    paid: dict = {}                                  # (pid, season) -> {(stint, club, amount)}
    for name in BWAR_FILES:
        path = bwar_root / name
        if not path.exists():
            continue
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
            for row in csv.DictReader(handle):
                pid = by_mlbam.get(int(row["mlb_ID"])) if (row.get("mlb_ID") or "").isdigit() else None
                if pid is None or not (row.get("year_ID") or "").isdigit():
                    continue
                key = (pid, int(row["year_ID"]))
                stint = int(row["stint_ID"]) if (row.get("stint_ID") or "").isdigit() else 1
                stints.setdefault(key, set()).add((stint, row["team_ID"]))
                try:
                    amount = int(float(row.get("salary") or ""))
                except ValueError:
                    continue
                if amount > 0:
                    paid.setdefault(key, set()).add((stint, row["team_ID"], amount))
    votes: dict = {}                                 # (season, their code) -> {site code: players}
    for key, found in stints.items():
        mine = site_team.get(key) or set()
        if len(found) == 1 and len(mine) == 1:
            club = next(iter(found))[1]
            tally = votes.setdefault((key[1], club), {})
            code = next(iter(mine))
            tally[code] = tally.get(code, 0) + 1
    codes = {key: max(tally, key=tally.get) for key, tally in votes.items()}
    out = []
    for (pid, season), found in paid.items():
        seen = set()
        for stint, club, amount in sorted(found):
            if amount in seen:
                continue
            seen.add(amount)
            out.append((pid, season, codes.get((season, club)), amount))
    return out


# ------------------------------------------------------------------ Retrosheet (before 2010)

class ClubNames:
    """Retrosheet's club codes as the names the clubs used on a given day (CurrentNames.csv, which
    has today's franchises under every name they have had), with TEAMABR.TXT's one name per code
    for the clubs that are gone (the Federal League, the 1800s)."""

    def __init__(self, text: str, every: str = ""):
        self.spans: dict = {}
        self.plain = {row[0].strip(): f"{row[2].strip()} {row[3].strip()}"
                      for row in csv.reader(io.StringIO(every)) if len(row) >= 4 and row[0].strip()}
        for row in csv.reader(io.StringIO(text)):
            if len(row) < 8 or not row[1].strip():
                continue
            try:
                month, day, year = (int(part) for part in row[7].split("/"))
            except ValueError:
                continue
            self.spans.setdefault(row[1].strip(), []).append((f"{year:04d}-{month:02d}-{day:02d}", f"{row[4].strip()} {row[5].strip()}"))
        for spans in self.spans.values():
            spans.sort()

    def at(self, code: str, day: str) -> str | None:
        spans = self.spans.get(code)
        if not spans:
            return self.plain.get(code)
        name = spans[0][1]
        for first, text in spans:
            if first <= day:
                name = text
        return name


RETRO_KINDS = {"T": "Trade", "P": "Purchased", "F": "Signed", "Fa": "Signed", "Fb": "Signed", "Fo": "Signed",
               "Fg": "Free agent", "Fc": "Compensation", "R": "Released", "Da": "Draft", "Dn": "Draft",
               "Df": "Draft", "Ds": "Draft", "Dv": "Draft", "D": "Rule 5 draft", "Dm": "Minor league draft",
               "W": "Waivers", "Wf": "Waivers", "X": "Expansion draft", "Xe": "Expansion draft",
               "Xm": "Expansion draft", "Xp": "Expansion draft", "C": "Conditional deal", "J": "Jumped",
               "L": "Loaned", "A": "Assigned", "M": "Rights", "Mr": "Rights", "V": "Assigned", "Vg": "Assigned",
               "Z": "Retired", "Zr": "Unretired", "U": "Moved", "Tn": "Trade", "Tp": "Trade"}
RETURNED = {"Cr": "a conditional deal", "Dr": "a draft selection", "Jr": "jumping clubs", "Lr": "a loan",
            "Pr": "a purchase", "Tr": "a trade", "Wr": "a waiver claim", "Xr": "the expansion draft"}
VOIDED = {"Tv": "Trade", "Pv": "Purchase", "Fv": "Free-agent signing", "Wv": "Waiver claim"}
DRAFT_PHASE = {"S": "secondary phase", "A": "secondary phase, active", "L": "American Legion phase", "D": "Dominican draft"}


def _day(stamp: str) -> str:
    """Retrosheet's yyyymmdd (00 where unknown) as YYYY-MM-DD."""
    stamp = (stamp or "").strip().ljust(8, "0")
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"


MONTHS = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _day_words(day: str) -> str:
    """"1919-12-26" as "Dec 26, 1919"; "1905-07-00" as "Jul 1905"; "1905-00-00" as "1905"."""
    year, month, date = (int(part) for part in day.split("-"))
    if not 1 <= month <= 12:
        return str(year)
    return f"{MONTHS[month]} {date}, {year}" if date else f"{MONTHS[month]} {year}"


def retrosheet_moves(rows: list, names: ClubNames, people: dict, before: int = WIRE_FROM) -> list:
    """[(retro id, day, order, kind, text)] for every player row dated before ``before``.

    ``rows`` are the database's records as lists; ``people`` is {retro id: display name}."""
    groups: dict = {}
    for index, row in enumerate(rows):
        row = [field.strip() for field in row] + [""] * 16
        row.append(index)
        groups.setdefault(row[5], []).append(row)

    def club(code, league, day):
        if not code:
            return ""
        if league.startswith("("):                   # a minor-league club: "Baltimore (International)"
            return f"{code} {league}"
        name = names.at(code, day if "-00" not in day else day[:4] + "-01-01")
        return f"the {name}" if name else code

    def who(row, mine):
        """How one row of a deal reads inside another player's sentence: his name, and the day he
        followed when he was sent later (a player to be named)."""
        if not row[6]:
            return dollars(row[15]) or "other considerations"
        name = people.get(row[6]) or row[6]
        other = _day(row[0])
        return f"{name} (sent {_day_words(other)})" if other > mine and "-00" not in other else name

    out = []
    for group in groups.values():
        for row in group:
            player, kind = row[6], row[7]
            if kind == "p":
                kind = "P"
            day = _day(row[0])
            if player not in people:
                continue                              # cash, or a player who never reached the majors
            if int(day[:4]) >= before:
                continue
            origin, target = club(row[8], row[9], day), club(row[10], row[11], day)
            extra = dollars(row[15])
            if kind in ("T", "Tn", "Tp"):
                same = [other for other in group if other is not row and other[8] == row[8] and other[10] == row[10]]
                back = [other for other in group if other[8] == row[10] and other[10] == row[8]]
                rest = [other for other in group if other is not row and other not in same and other not in back]
                text = f"Traded by {origin} to {target}" if kind != "Tp" else f"Sent by {origin} to {target} to complete an earlier trade"
                if same:
                    text += " with " + listing([who(other, day) for other in same])
                if back:
                    text += " for " + listing([who(other, day) for other in back])
                if extra:
                    text += f" ({extra})"
                first = min(_day(other[0]) for other in group)
                if first < day and "-00" not in first and kind != "Tp":
                    text += f", completing the trade of {_day_words(first)}"
                if kind == "Tn":
                    text += "; he refused to report"
                text += "."
                if rest:
                    text += " Part of a deal with more than two clubs."
            elif kind == "P":
                text = f"Purchased by {target} from {origin}" if origin else f"Purchased by {target}"
                text += (f" for {extra}" if extra else "") + "."
            elif kind in ("F", "Fo"):
                text = f"Signed as a free agent with {target}."
            elif kind == "Fa":
                text = f"Signed as an amateur free agent with {target}" + (f" ({extra})" if extra else "") + "."
            elif kind == "Fb":
                text = f"Signed as an amateur free agent with {target} (a bonus player, kept on the major-league roster)."
            elif kind == "Fg":
                text = f"Granted free agency by {origin}." if origin else "Granted free agency."
            elif kind == "Fc":
                text = f"Chosen by {target} from {origin} as compensation for a free agent."
            elif kind == "R":
                text = f"Released by {origin}." if origin else "Released."
            elif kind in ("Da", "Dn", "Dv"):
                month = {"01": "January ", "06": "June "}.get(day[5:7], "")
                text = f"Drafted by {target}"
                if row[13].isdigit():
                    text += f" in the {ordinal(row[13])} round"
                if row[14].isdigit():
                    text += f" ({ordinal(row[14])} pick)"
                text += f" of the {month}{day[:4]} amateur draft"
                if DRAFT_PHASE.get(row[12]):
                    text += f", {DRAFT_PHASE[row[12]]}"
                signed = _day(row[3]) if row[3] else ""
                if kind == "Dn":
                    text += ", but did not sign"
                elif kind == "Dv":
                    text += "; the pick was voided"
                elif signed and signed[:4] != "0000":
                    text += f"; signed {_day_words(signed)}"
                text += "."
            elif kind in ("D", "Dm", "Df", "Ds"):
                which = {"D": "Rule 5 draft", "Dm": "minor league draft", "Df": "first-year draft", "Ds": "special draft"}[kind]
                text = f"Drafted by {target}" + (f" from {origin}" if origin else "") + f" in the {which}."
            elif kind in ("W", "Wf"):
                text = f"Claimed on waivers by {target}" + (f" from {origin}" if origin else "") + "."
            elif kind in ("X", "Xe", "Xm", "Xp"):
                text = f"Drafted by {target}" + (f" from {origin}" if origin else "") + " in the expansion draft"
                text += (f" ({ordinal(row[14])} pick)" if row[14].isdigit() else "") + "."
            elif kind == "C":
                text = f"Sent by {origin} to {target} in a conditional deal" + (f" ({extra})" if extra else "") + "."
            elif kind in RETURNED:
                text = f"Returned to {target} by {origin} after {RETURNED[kind]}." if origin and target else f"Returned after {RETURNED[kind]}."
            elif kind in VOIDED:
                text = f"{VOIDED[kind]} voided" + (f": {origin} to {target}" if origin and target else f" ({target or origin})" if target or origin else "") + "."
            elif kind == "J":
                text = f"Jumped from {origin} to {target}."
            elif kind == "L":
                text = f"Loaned by {origin} to {target}."
            elif kind == "A":
                text = f"Assigned by {origin} to {target}."
            elif kind == "M":
                text = f"Rights obtained by {target} in a working agreement with {origin}."
            elif kind == "Mr":
                text = f"Rights returned to {target} when its working agreement with {origin} ended."
            elif kind == "V":
                text = f"Assigned to {target} by the league."
            elif kind == "Vg":
                text = f"Assigned to league control by {origin}."
            elif kind == "Z":
                text = "Voluntarily retired" + (f" from {origin}" if origin else "") + "."
            elif kind == "Zr":
                text = "Returned from the voluntarily retired list."
            elif kind == "U":
                text = (f"Went from {origin} to {target}" if origin and target else f"Joined {target}" if target
                        else f"Left {origin}" if origin else "Changed clubs") + " (how is not recorded)."
            else:
                continue
            label = RETRO_KINDS.get(kind) or ("Returned" if kind in RETURNED else "Voided")
            out.append((player, day, f"{row[1] or '0'}{int(row[5]) if row[5].isdigit() else 0:07d}{row[-1]:07d}", label, text))
    return out


def fetch_retrosheet(folder: Path, session) -> dict:
    """Build ledger/retrosheet.json.gz: {"rows": [[mlbam, fangraphs id, day, order, kind, text]]}."""
    people, ids = {}, {}
    for part in "0123456789abcdef":
        for row in csv.DictReader(io.StringIO(_get(session, REGISTER.format(part)).decode("utf-8"))):
            retro = row.get("key_retro")
            if retro:
                name = " ".join(word for word in (row.get("name_first"), row.get("name_last"), row.get("name_suffix")) if word)
                people[retro] = name
                ids[retro] = (int(row["key_mlbam"]) if (row.get("key_mlbam") or "").isdigit() else None,
                              int(row["key_fangraphs"]) if (row.get("key_fangraphs") or "").isdigit() else None)
        time.sleep(0.5)
    names = ClubNames(_get(session, RETRO_NAMES).decode("latin-1"), _get(session, RETRO_CLUBS).decode("latin-1"))
    with zipfile.ZipFile(io.BytesIO(_get(session, RETRO_ZIP))) as archive:
        inner = next(name for name in archive.namelist() if name.lower().endswith("tran.txt"))
        rows = list(csv.reader(io.StringIO(archive.read(inner).decode("latin-1"))))
    moves = retrosheet_moves(rows, names, people)
    kept = [[*ids[retro], day, order, kind, text] for retro, day, order, kind, text in moves
            if retro in ids and any(ids[retro])]
    data = {"built": dt.date.today().isoformat(), "records": len(rows), "rows": kept}
    _write_json(folder / "retrosheet.json.gz", data)
    return data


# ------------------------------------------------------------------ MLB's wire (from 2010)

WIRE_KINDS = {"TR": ("Trade", 0), "SFA": ("Signed", 0), "SGN": ("Signed", 0), "REL": ("Released", 0),
              "CLW": ("Waivers", 0), "WA": ("Waivers", 0), "DFA": ("Free agent", 0), "RET": ("Retired", 0),
              "DES": ("Designated", 0), "PUR": ("Purchased", 0), "ACQ": ("Acquired", 0), "LON": ("Loaned", 0),
              "R5": ("Rule 5 draft", 0), "R5M": ("Rule 5 draft", 0), "DR": ("Draft", 0), "SU": ("Suspended", 0),
              "DEI": ("Ineligible", 0), "DEC": ("Died", 0),
              "ASG": ("Assigned", 1), "OPT": ("Optioned", 1), "CU": ("Recalled", 1), "SE": ("Selected", 1),
              "CP": ("Selected", 1), "OUT": ("Outrighted", 1), "RTN": ("Returned", 1), "SC": ("Roster", 1),
              "RE": ("Reinstated", 1), "RES": ("Roster", 1)}
WIRE_SKIP = ("NUM",)                     # a number change (every player wears 42 for a day each April)


def wire_kind(code: str, text: str) -> tuple:
    """(label, minor) for one wire item."""
    label, minor = WIRE_KINDS.get(code, ((code or "Move").title(), 1))
    if code == "SC":
        low = text.lower()
        if "injured list" in low or "disabled list" in low:
            label = "Activated" if re.search(r"\b(activated|reinstated|returned)\b", low) else "Injured list"
        elif re.search(r"\b(activated|reinstated)\b", low):
            label = "Activated"
    return label, minor


def month_span(year: int, month: int) -> tuple:
    return f"{year}-{month:02d}-01", f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"


def parse_wire(payload: dict) -> list:
    """[[id, mlbam, day, type code, sentence]] with repeats dropped. A trade is one id and one
    sentence, listed once for each player in it, so a repeat is the same id for the same player."""
    out, seen = [], set()
    for item in payload.get("transactions") or []:
        person, text = (item.get("person") or {}).get("id"), " ".join((item.get("description") or "").split())
        if not person or not text or not item.get("date") or (item.get("id"), person) in seen:
            continue
        if item.get("typeCode") in WIRE_SKIP or "All-Stars" in text:      # nor is an All-Star roster a move
            continue
        seen.add((item.get("id"), person))
        out.append([item.get("id") or 0, person, item["date"][:10], item.get("typeCode") or "", text])
    return out


def fetch_wire(folder: Path, session, today: dt.date, delay: float = 1.0) -> int:
    """Bring ledger/wire/<year>-<month>.json.gz up to date. Returns the months fetched."""
    done = 0
    for year in range(WIRE_FROM, today.year + 1):
        for month in range(1, 13):
            first, last = month_span(year, month)
            if first > today.isoformat():
                break
            path = folder / "wire" / f"{year}-{month:02d}.json.gz"
            have = _read_json(path)
            settled = (dt.date.fromisoformat(last) + dt.timedelta(days=WIRE_SETTLES)).isoformat()
            if have and have.get("fetched", "") >= settled:
                continue
            payload = json.loads(_get(session, WIRE_URL.format(first, last)))
            _write_json(path, {"fetched": today.isoformat(), "rows": parse_wire(payload)})
            done += 1
            time.sleep(delay)
    return done


def draft_month(year: int) -> str:
    return "07" if year >= 2021 else "06"            # the draft moved to All-Star week in 2021


def parse_draft(payload: dict, year: int) -> list:
    """[[mlbam, day, sentence]] for one year's draft."""
    out = []
    for group in (payload.get("drafts") or {}).get("rounds") or []:
        for pick in group.get("picks") or []:
            person, club = (pick.get("person") or {}).get("id"), (pick.get("team") or {}).get("name")
            if not person or not club:
                continue
            number, overall = str(pick.get("pickRound") or ""), pick.get("pickNumber")
            text = f"Drafted by the {club}"
            text += f" in the {ordinal(int(number))} round" if number.isdigit() else f" in round {number}" if number else ""
            text += f" ({ordinal(overall)} overall)" if overall else ""
            text += f" of the {year} amateur draft"
            school = (pick.get("school") or {}).get("name")
            text += f", out of {school}." if school else "."
            out.append([person, f"{year}-{draft_month(year)}-00", text])
    return out


def fetch_drafts(folder: Path, session, today: dt.date, delay: float = 1.0) -> int:
    done = 0
    for year in range(WIRE_FROM, today.year + 1):
        path = folder / "draft" / f"{year}.json.gz"
        have = _read_json(path)
        if have and have.get("fetched", "") >= f"{year}-10-01":
            continue
        if today.isoformat() < f"{year}-06-01":
            continue
        payload = json.loads(_get(session, DRAFT_URL.format(year)))
        _write_json(path, {"fetched": today.isoformat(), "rows": parse_draft(payload, year)})
        done += 1
        time.sleep(delay)
    return done


# ------------------------------------------------------------------ current contracts (RosterResource)

DEAL_WORDS = {"GUARANTEED": "", "CLUB OPTION": "Club option", "PLAYER OPTION": "Player option",
              "MUTUAL OPTION": "Mutual option", "VESTING OPTION": "Vesting option", "OPT OUT": "Opt-out",
              "POST OPT OUT": "After opt-out", "ARB (TBD)": "Arbitration", "PRE-ARB (TBD)": "Pre-arb",
              "PRE-ARB": "Pre-arb"}


def parse_payroll(page: str, first_season: int) -> dict:
    """{FanGraphs id: {"summary", "notes", "years"}} from one club's payroll page."""
    found = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', page, re.S)
    if not found:
        raise ValueError("no page data")
    queries = json.loads(found.group(1))["props"]["pageProps"]["dehydratedState"]["queries"]
    contracts = next(query["state"]["data"]["dataContract"] for query in queries
                     if isinstance(query["state"].get("data"), dict) and "dataContract" in query["state"]["data"])
    out = {}
    for contract in contracts:
        summary = contract.get("contractSummary") or {}
        pid = str(summary.get("playerId") or "")
        if not pid.isdigit():
            continue
        years = []
        for year in contract.get("contractYears") or []:
            kind = (year.get("Type") or "").upper()
            if kind.startswith("FREE AGENT") or not year.get("Season") or year["Season"] < first_season:
                continue
            amount = year.get("Salary")
            years.append([int(year["Season"]), int(round(amount)) if amount else None, DEAL_WORDS.get(kind, kind.capitalize())])
        notes = [text for text in (summary.get("LongContractSummaryPayrollNote"), summary.get("NoTradeNotes")) if text]
        if summary.get("servicetime"):
            notes.append(f"Service time {summary['servicetime']}")
        text = contract.get("description") or ""
        if "TBD" in text:                         # "1 yr, TBD (2027)": a year of club control, not a deal
            text = ""
        if text or years:
            out[int(pid)] = {"summary": text, "notes": notes if text else [], "years": years}
    return out


def fetch_deals(folder: Path, session, today: dt.date, delay: float = 2.0) -> dict:
    """Every club's page, or the previous file when one cannot be read."""
    path = folder / "deals.json.gz"
    try:
        deals = {}
        for club in CLUB_PAGES:
            page = _get(session, PAYROLL.format(club), FANGRAPHS_AGENT).decode("utf-8", "replace")
            deals.update(parse_payroll(page, today.year))
            time.sleep(delay)
        if len(deals) < 300:
            raise ValueError(f"only {len(deals)} contracts")
        _write_json(path, {"fetched": today.isoformat(), "deals": {str(pid): body for pid, body in deals.items()}})
    except Exception:
        log.exception("RosterResource contracts not read; keeping the previous ones")
    have = _read_json(path) or {}
    return {int(pid): body for pid, body in (have.get("deals") or {}).items()}


# ------------------------------------------------------------------ build

def build(output: Path, today: dt.date | None = None, fetching: bool = True, session=None) -> dict:
    today = today or dt.date.today()
    folder = output / FOLDER
    if fetching:
        import requests
        session = session or requests.Session()
    report = {}
    if fetching and not (folder / "retrosheet.json.gz").exists():
        report["retrosheet_records"] = fetch_retrosheet(folder, session)["records"]
    if fetching:
        report["wire_months"] = fetch_wire(folder, session, today)
        report["drafts"] = fetch_drafts(folder, session, today)
    deals = fetch_deals(folder, session, today) if fetching else {
        int(pid): body for pid, body in ((_read_json(folder / "deals.json.gz") or {}).get("deals") or {}).items()}
    con = sqlite3.connect(f"file:{output / 'baseball.sqlite'}?mode=ro", uri=True)
    try:
        pids = {row[0] for row in con.execute("SELECT pid FROM players")}
        by_mlbam = {mlbam: pid for pid, mlbam in con.execute("SELECT pid, mlbam FROM players WHERE mlbam IS NOT NULL")}
        pay = salaries(output / "bwar", con)
    finally:
        con.close()
    moves = []
    for mlbam, fangraphs, day, order, kind, text in (_read_json(folder / "retrosheet.json.gz") or {}).get("rows") or []:
        pid = by_mlbam.get(mlbam) or (fangraphs if fangraphs in pids else None)
        if pid:
            moves.append((pid, day, "0" + order, kind, text, 0))
    for path in sorted((folder / "draft").glob("*.json.gz")):
        for mlbam, day, text in (_read_json(path) or {}).get("rows") or []:
            if mlbam in by_mlbam:
                moves.append((by_mlbam[mlbam], day, "0", "Draft", text, 0))
    for path in sorted((folder / "wire").glob("*.json.gz")):
        for ident, mlbam, day, code, text in (_read_json(path) or {}).get("rows") or []:
            if mlbam in by_mlbam:
                if code in WIRE_SKIP or "All-Stars" in text:
                    continue
                label, minor = wire_kind(code, text)
                moves.append((by_mlbam[mlbam], day, f"1{ident:012d}", label, text, minor))
    deals = {pid: body for pid, body in deals.items() if pid in pids}
    report.update(ledgerdb.write(output / FILE, pay, deals, moves, META))
    return report


def refresh(output: Path, force: bool = False, fetching: bool = True) -> dict | None:
    """Rebuild ledger.sqlite when it is a week old (or missing, or ``force``). None when it was fresh."""
    target = output / FILE
    if not force and target.exists() and time.time() - target.stat().st_mtime < MAX_AGE:
        return None
    return build(output, fetching=fetching)


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--output", type=Path, required=True, help="the data folder holding baseball.sqlite")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-fetch", action="store_true", help="build from what is already in ledger/")
    args = parser.parse_args(argv)
    report = refresh(args.output, force=args.force, fetching=not args.no_fetch)
    print("ledger.sqlite is less than a week old" if report is None else json.dumps(report))


if __name__ == "__main__":
    main()
