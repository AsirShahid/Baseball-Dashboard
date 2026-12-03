"""One-tap season ranges: the usual eras of the game, plus Latest / Last 5 / All time.

The era boundaries are the conventional ones (Wikipedia's Major League Baseball history: dead ball
about 1900-1919, live ball from 1920, expansion from 1961, steroids from the 1990s to the mid-2000s),
not an official MLB list. Statcast is split off because Baseball Savant's data starts in 2015.
Same idea as basketball.asir.dev (web/eras.py there); NOTES.md, 2026-12-03.
"""
from __future__ import annotations

# (name, first season, last season or None for "through the latest", what marks it)
ERAS = (
    ("19th century", 1871, 1900, "1871 (the National Association) to 1900"),
    ("Dead ball", 1901, 1919, "1901, when the American League became a major league, to 1919: few home runs"),
    ("Live ball", 1920, 1941, "1920, when clean baseballs replaced scuffed ones and Ruth hit 54 home runs, to 1941"),
    ("Integration", 1942, 1960, "1942 to 1960: World War II and Jackie Robinson's debut (1947), until expansion"),
    ("Expansion", 1961, 1976, "1961, the first expansion, to 1976: the lowered mound (1969) and the AL's DH (1973)"),
    ("Free agency", 1977, 1993, "1977, the first season after free agency began, to 1993"),
    ("Steroid", 1994, 2005, "1994 to 2005, when MLB began suspending first-time offenders"),
    ("Post-steroid", 2006, 2014, "2006 to 2014: drug testing with suspensions, before Statcast"),
    ("Statcast", 2015, None, "2015 on: the seasons Baseball Savant's Statcast data covers"),
)


def _span(lo: int, hi: int) -> str:
    if lo == hi:
        return str(lo)
    return f"{lo}\u2013{hi % 100:02d}" if lo // 100 == hi // 100 else f"{lo}\u2013{hi}"


def presets(first: int, latest: int) -> dict:
    """{"quick": [...], "eras": [...]}, each {name, lo, hi, ...} clamped to the seasons on file."""
    if not first or not latest:
        return {"quick": [], "eras": []}
    eras = []
    for name, lo, hi, note in ERAS:
        lo, hi = max(lo, first), min(latest if hi is None else hi, latest)
        if lo <= hi:
            eras.append({"name": name, "lo": lo, "hi": hi, "note": note, "span": _span(lo, hi)})
    quick = [{"name": str(latest), "lo": latest, "hi": latest},
             {"name": "Last 5", "lo": max(first, latest - 4), "hi": latest},
             {"name": "All time", "lo": first, "hi": latest}]
    return {"quick": quick, "eras": eras}
