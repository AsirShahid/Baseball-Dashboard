"""Awards and honours: what a player won, for his page and the Compare board.

The same file runs on the basketball and baseball sites. ``honors.json`` in the data root is
written by pipeline/honors.py::

    {"updated": "YYYY-MM-DD",
     "hall": "Naismith Memorial Basketball Hall of Fame",
     "years": "what a year means on this site, shown under the list (optional)",
     "kinds": [{"key": "mvp", "label": "MVP",
                "board": "MVP"                      (the row's head on Compare; optional),
                "about": "Most Valuable Player"     (the line under that head; optional),
                "note": "..."                       (a hover line; optional),
                "parts": [["allnba1", "First"], ...] (the kind adds these lists up; optional)}],
     "players": {"<player id>": {"hof": [2009, "Player"], "mvp": [1988, 1991], "allnba1": [...]}}}

A list holds one year per award, so a year can repeat (baseball played two All-Star Games a
year from 1959 to 1962 and each counts). ``hof`` is [year inducted, inducted as].

``where`` is set by the app (web/__init__.py) to a function that returns the file's path; with
no file every player simply has no honours.
"""

from __future__ import annotations

import json

where = None                      # () -> pathlib.Path of honors.json
_cache: dict = {"stamp": None, "value": {}, "since": {}}


def data() -> dict:
    """honors.json, re-read only when it changes on disk; {} when it is missing or broken."""
    if where is None:
        return {}
    path = where()
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return {}
    if _cache["stamp"] != stamp:
        try:
            value = json.loads(path.read_text())
        except (OSError, ValueError):
            value = {}
        _cache.update(stamp=stamp, value=value if isinstance(value, dict) else {}, since={})
    return _cache["value"]


def _since(kind) -> int | None:
    """The first year anyone in the file won this kind: before it, the award did not exist."""
    found = data()
    if kind["key"] not in _cache["since"]:
        keys = [key for key, _ in kind.get("parts") or []] or [kind["key"]]
        years = [record[key][0] for record in (found.get("players") or {}).values() for key in keys if record.get(key)]
        _cache["since"][kind["key"]] = min(years) if years else None
    return _cache["since"][kind["key"]]


def years_text(years) -> str:
    """1991, 1992, 1996 to 1998 as "1991, 1992, 1996–1998": a run of three or more is a range.
    Two neighbours stay apart, because "1991–92" reads as one basketball season."""
    seen = sorted(set(years))
    out, i = [], 0
    while i < len(seen):
        j = i
        while j + 1 < len(seen) and seen[j + 1] == seen[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{seen[i]}\u2013{seen[j]}")
        else:
            out.extend(str(year) for year in seen[i:j + 1])
        i = j + 1
    return ", ".join(out)


def _hall(entry, name) -> dict | None:
    if not entry:
        return None
    year, role = entry[0], (entry[1] if len(entry) > 1 else "") or "Player"
    other = "" if role == "Player" else role.lower()
    return {"year": year, "as": role,
            "text": f"Hall of Fame {year}" + (f" \u00b7 {other}" if other else ""),
            "short": f"HOF {year}",
            "title": f"{name or 'Hall of Fame'}, inducted {year}" + (f" as {_article(other)} {other}" if other else "")}


def _article(word: str) -> str:
    return "an" if word[:1] in "aeiou" else "a"


def _item(kind, record) -> dict | None:
    """One kind for one player: how many, which years, and how it splits (10 First, 1 Second)."""
    parts = kind.get("parts")
    if parts:
        lists = [(text, record.get(key) or []) for key, text in parts]
        years = [year for _, found in lists for year in found]
        # "10 First, 1 Second"; "First Team" for one selection; "all First Team" when every one was.
        made = [(text, found) for text, found in lists if found]
        detail = ", ".join(f"{len(found)} {text}" for text, found in made)
        if len(made) == 1:
            detail = ("" if len(years) == 1 else "all ") + made[0][0] + " Team"
    else:
        years, detail = record.get(kind["key"]) or [], ""
    if not years:
        return None
    return {"key": kind["key"], "label": kind.get("label") or kind["key"], "count": len(years),
            "years": years_text(years), "detail": detail, "note": kind.get("note") or ""}


def of(pid) -> dict | None:
    """A player's honours for his page: {"hof", "awards", "years"}; None when he has none."""
    found = data()
    record = (found.get("players") or {}).get(str(pid))
    if not record:
        return None
    awards = [item for item in (_item(kind, record) for kind in found.get("kinds") or []) if item]
    hall = _hall(record.get("hof"), found.get("hall"))
    if not awards and not hall:
        return None
    return {"hof": hall, "awards": awards, "years": found.get("years") or "" if awards else ""}


def hall(pid) -> dict | None:
    found = data()
    return _hall(((found.get("players") or {}).get(str(pid)) or {}).get("hof"), found.get("hall"))


def board_rows(pids, last_years=None) -> list:
    """Rows for the Compare board (web/compareboard.py): a "Career honors" heading, then each
    kind that has a board head and that one of the picks won, as counts. Empty when none did.

    ``last_years`` (each pick's last season) leaves a cell empty, not zero, when he had retired
    before the award was first given: Bill Russell has no Finals MVP because there was none."""
    found = data()
    players = found.get("players") or {}
    records = [players.get(str(pid)) or {} for pid in pids]
    last_years = list(last_years or []) + [None] * len(records)
    rows = []
    for kind in found.get("kinds") or []:
        if not kind.get("board"):
            continue
        counts = [(_item(kind, record) or {}).get("count", 0) for record in records]
        if not any(counts):
            continue
        since = _since(kind)
        values = [None if not count and since and last and last < since else float(count)
                  for count, last in zip(counts, last_years)]
        rows.append({"head": kind["board"], "name": kind.get("about") or "", "better": True, "values": values,
                     "texts": ["" if value is None else str(int(value)) for value in values]})
    return [{"section": "Career honors"}] + rows if rows else []
