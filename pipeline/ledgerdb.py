"""Write ledger.sqlite: salaries by season, current deals and transactions (read by web/ledger.py).

The same file runs on the basketball and baseball sites; each site's pipeline/ledger.py gathers
the rows and hands them here. The file is built beside the old one and swapped in, so the site
never reads half of it.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

FILE = "ledger.sqlite"
SCHEMA = """
CREATE TABLE salary (pid INTEGER NOT NULL, season INTEGER NOT NULL, seq INTEGER NOT NULL, team TEXT,
                     amount INTEGER NOT NULL, PRIMARY KEY (pid, season, seq)) WITHOUT ROWID;
CREATE TABLE deal (pid INTEGER PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE move (pid INTEGER NOT NULL, day TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL,
                   text TEXT NOT NULL, minor INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (pid, day, seq)) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""


def write(target: Path, salaries, deals, moves, meta: dict) -> dict:
    """``salaries``: (pid, season, team, amount) in the order to show within a season.
    ``deals``: {pid: {"summary", "notes", "years"}}. ``moves``: (pid, day, order, kind, text, minor),
    where ``order`` sorts the moves of one day. Returns the counts."""
    tmp = target.with_name(target.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    try:
        con.executescript(SCHEMA)
        seqs: dict = {}
        pay = []
        for pid, season, team, amount in sorted(salaries, key=lambda row: (row[0], row[1])):
            seq = seqs[(pid, season)] = seqs.get((pid, season), -1) + 1
            pay.append((int(pid), int(season), seq, team or None, int(amount)))
        con.executemany("INSERT INTO salary VALUES (?, ?, ?, ?, ?)", pay)
        con.executemany("INSERT INTO deal VALUES (?, ?)",
                        [(int(pid), json.dumps(body, separators=(",", ":"), ensure_ascii=False))
                         for pid, body in sorted(deals.items())])
        seqs, rows, seen = {}, [], set()
        for pid, day, order, kind, text, minor in sorted(moves, key=lambda row: (row[0], row[1], row[2])):
            if (pid, day, kind, text) in seen:            # the same move reported twice
                continue
            seen.add((pid, day, kind, text))
            seq = seqs[(pid, day)] = seqs.get((pid, day), -1) + 1
            rows.append((int(pid), day, seq, kind, text, 1 if minor else 0))
        con.executemany("INSERT INTO move VALUES (?, ?, ?, ?, ?, ?)", rows)
        meta = {**meta, "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
        con.executemany("INSERT INTO meta VALUES (?, ?)", sorted((key, str(value)) for key, value in meta.items()))
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()
    os.chmod(tmp, 0o644)
    os.replace(tmp, target)
    return {"salaries": len(pay), "paid_players": len({row[0] for row in pay}), "deals": len(deals),
            "moves": len(rows), "moved_players": len({row[0] for row in rows})}
