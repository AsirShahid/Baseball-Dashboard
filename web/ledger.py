"""Salaries by season and transaction history, for the player page.

The same file runs on the basketball and baseball sites. ``ledger.sqlite`` in the data root is
written by pipeline/ledger.py::

    salary(pid, season, seq, team, amount)   what a club paid him that season, in dollars; team
                                             is the site's own code (or NULL)
    deal(pid, body)                          his current contract as JSON (optional):
                                             {"summary": "9 yr, $360M (2023-31)", "notes": [..],
                                              "years": [[2027, 40000000, "Club option"], ...]}
    move(pid, day, seq, kind, text, minor)   one transaction: day is YYYY-MM-DD, with 00 for a
                                             month or day nobody recorded; kind is the short
                                             label ("Trade"); minor marks roster housekeeping
                                             that the page hides until asked
    meta(key, value)                         season_style ("split": 1998 is 1997-98),
                                             salary_source, salary_note, moves_source,
                                             moves_note, minor_label, updated

``where`` is set by the app (web/__init__.py) to a function that returns the file's path; with no
file every player simply has no ledger.
"""

from __future__ import annotations

import json
import sqlite3

where = None                      # () -> pathlib.Path of ledger.sqlite
MONTHS = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _open():
    if where is None:
        return None
    path = where()
    try:
        if not path.exists():
            return None
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except (OSError, sqlite3.Error):
        return None


def money(amount) -> str:
    """33140000 as "$33,140,000"."""
    return f"${int(amount):,}" if amount is not None else ""


def short_money(amount) -> str:
    """33140000 as "$33.1M", 545000 as "$545K", 800 as "$800"."""
    amount = int(amount or 0)
    if amount >= 999_950_000:
        return f"${amount / 1e9:.2f}B"
    if amount >= 1_000_000:
        return f"${amount / 1e6:.1f}M"
    return f"${amount / 1000:.0f}K" if amount >= 10_000 else f"${amount:,}"


def season_text(season: int, style: str) -> str:
    return f"{season - 1}-{season % 100:02d}" if style == "split" else str(season)


def day_text(day: str) -> str:
    """"1919-12-26" as "Dec 26, 1919"; "1905-07-00" as "Jul 1905"; "1905-00-00" as "1905"."""
    try:
        year, month, date = (int(part) for part in str(day).split("-"))
    except ValueError:
        return str(day or "")
    if not 1 <= month <= 12:
        return str(year)
    return f"{MONTHS[month]} {date}, {year}" if date else f"{MONTHS[month]} {year}"


def _pay(rows, style) -> dict | None:
    if not rows:
        return None
    top = max(amount for _, _, amount in rows)
    out, seen = [], set()
    for season, team, amount in rows:
        out.append({"season": season, "label": season_text(season, style), "team": team, "amount": amount,
                    "text": money(amount), "share": round(100 * amount / top, 1) if top else 0,
                    "again": season in seen, "top": amount == top})
        seen.add(season)
    return {"rows": out, "seasons": len(seen), "total": money(sum(amount for _, _, amount in rows)),
            "total_short": short_money(sum(amount for _, _, amount in rows))}


def _deal(body, style, after) -> dict | None:
    """His current contract: the summary line and the seasons still to come (after his last paid one)."""
    try:
        found = json.loads(body) if body else None
    except ValueError:
        found = None
    if not isinstance(found, dict):
        return None
    years = [{"season": season, "label": season_text(season, style), "amount": amount,
              "text": money(amount) if amount else "", "what": what or ""}
             for season, amount, what in found.get("years") or [] if season > after]
    if not found.get("summary") and not years:
        return None
    return {"summary": found.get("summary") or "", "notes": found.get("notes") or [], "years": years}


def of(pid) -> dict | None:
    """A player's ledger for his page: {"pay", "deal", "moves", "meta"}; None when there is nothing."""
    con = _open()
    if con is None:
        return None
    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))
        style = meta.get("season_style") or "year"
        pay = _pay(con.execute("SELECT season, team, amount FROM salary WHERE pid = ? ORDER BY season, seq",
                               (pid,)).fetchall(), style)
        body = con.execute("SELECT body FROM deal WHERE pid = ?", (pid,)).fetchone()
        deal = _deal(body[0] if body else None, style, pay["rows"][-1]["season"] if pay else 0)
        moves = [{"day": day, "date": day_text(day), "kind": kind, "text": text, "minor": bool(minor)}
                 for day, kind, text, minor in con.execute(
                     "SELECT day, kind, text, minor FROM move WHERE pid = ? ORDER BY day, seq", (pid,))]
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if not pay and not deal and not moves:
        return None
    hidden = sum(1 for move in moves if move["minor"])
    return {"pay": pay, "deal": deal, "meta": meta,
            "moves": {"rows": moves, "count": len(moves), "hidden": hidden, "shown": len(moves) - hidden} if moves else None}
