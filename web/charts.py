"""The chart explorer's data, presets and old-link translation, and Compare."""
from __future__ import annotations

import numpy as np

from pipeline import teams as T

from . import compareboard, db, fmt, honors, queries, ranges

PRESETS = {
    "team": [
        ("Offense vs pitching", "pit:ERA+", "bat:wRC+"), ("Power and contact", "bat:HardHit%", "bat:Barrel%"),
        ("Plate discipline", "bat:K%", "bat:BB%"), ("Strikeouts and walks", "pit:BB%", "pit:K%"),
        ("Run prevention", "pit:FIP", "pit:ERA"), ("Hitting vs pitching fWAR", "pit:WAR", "bat:WAR"),
    ],
    "bat": [
        ("wRC+ vs fWAR", "wRC+", "WAR"), ("fWAR vs bWAR", "bWAR", "WAR"), ("OPS+ vs wRC+", "OPS+", "wRC+"),
        ("Power and contact", "HardHit%", "Barrel%"),
        ("Plate discipline", "K%", "BB%"), ("Speed and contact", "SB", "AVG"),
        ("Expected vs actual", "xwOBA", "wOBA"), ("Chase and whiff", "O-Swing%", "SwStr%"),
    ],
    "pit": [
        ("Strikeouts and walks", "BB%", "K%"), ("Run prevention", "FIP", "ERA"),
        ("SIERA vs fWAR", "SIERA", "WAR"), ("fWAR vs bWAR", "bWAR", "WAR"), ("Groundballs and homers", "GB%", "HR/FB"),
        ("Velocity and whiffs", "FBv", "SwStr%"), ("Luck", "BABIP", "LOB%"),
    ],
}
DEFAULTS = {"team": ("pit:ERA+", "bat:wRC+"), "bat": ("wRC+", "WAR"), "pit": ("FIP", "ERA")}


def team_colors() -> dict:
    """Team colors, lightened where a dark color would vanish on the dark page."""
    out = {}
    for code, hexcolor in {**T.HISTORIC_COLORS, **T.TEAM_COLORS}.items():
        n = int(hexcolor[1:], 16)
        rgb = [(n >> 16) & 255, (n >> 8) & 255, n & 255]
        lum = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255
        mix = 0.5 if lum < 0.35 else 0.15
        out[code] = "rgb(%d,%d,%d)" % tuple(round(c + (255 - c) * mix) for c in rgb)
    return out


def legacy_args(args) -> dict:
    """Old Dash share links (/?view=...&x_stat=...) -> /chart parameters."""
    view = "player" if str(args.get("view", "team")).lower().startswith("player") else "team"
    out = {"view": view}
    if args.get("season"):
        out["season"] = args.get("season")
    if args.get("season_end") and args.get("season_end") != args.get("season"):
        out["to"] = args.get("season_end")
    if view == "team":
        for axis in ("x", "y", "z"):
            stat = args.get(f"{axis}_stat")
            if stat:
                prefix = "pit" if str(args.get(f"{axis}_type", "Batting")).lower().startswith("pit") else "bat"
                out[axis] = f"{prefix}:{stat}"
        flags = {"color_rank": "rank", "logos": "logos", "trend": "trend", "era": "era", "traj": "path"}
        lg = args.get("league", "")
        if lg and lg != "All Teams":
            out["league"] = lg
    else:
        out["kind"] = "pit" if str(args.get("player_type", "")).lower().startswith("pitch") else "bat"
        for axis in ("x", "y", "z"):
            if args.get(f"p_{axis}_stat"):
                out[axis] = args.get(f"p_{axis}_stat")
        flags = {"p_color_rank": "rank", "p_trend": "trend", "p_era": "era", "p_traj": "path"}
        threshold = args.get("min_ip" if out["kind"] == "pit" else "min_pa")
        if threshold and threshold != "Qualified":
            out["min"] = threshold
        if args.get("team") and args.get("team") != "All Teams":
            out["team"] = args.get("team")
        if args.get("find"):
            out["find"] = args.get("find")
        if args.get("p_labels") in ("none", "all"):
            out["labels"] = {"none": "none", "all": "all"}[args.get("p_labels")]
    for old, new in flags.items():
        if args.get(old) == "true":
            out[new] = "1"
    if args.get("split") == "season":
        out["split"] = "season"
    return out


def chart_state(args) -> dict:
    view = "player" if args.get("view") == "player" else "team"
    kind = "pit" if args.get("kind") == "pit" else "bat"
    key = "team" if view == "team" else kind
    x, y = DEFAULTS[key]
    return {"view": view, "kind": kind, "x": args.get("x", x), "y": args.get("y", y), "z": args.get("z", ""),
            "season": args.get("season", ""), "to": args.get("to", ""), "split": args.get("split", ""),
            "path": args.get("path", ""), "era": args.get("era", ""), "trend": args.get("trend", ""),
            "rank": args.get("rank", ""), "logos": args.get("logos", "1" if view == "team" else ""),
            "mean": args.get("mean", "1"), "min": args.get("min", "q"), "team": args.get("team", ""),
            "league": args.get("league", ""), "pos": args.get("pos", ""), "find": [v.strip() for v in args.getlist("find") if v.strip()],
            "age_min": args.get("age_min", ""), "age_max": args.get("age_max", ""),
            "yr_min": args.get("yr_min", ""), "yr_max": args.get("yr_max", ""), "rookie": args.get("rookie", ""),
            "only": args.get("only", ""), "f": args.get("f", ""),
            "labels": args.get("labels", "standouts")}


def _axis(view: str, kind: str, raw: str):
    """(kind, stat, column) for an axis value, or None."""
    if not raw:
        return None
    if view == "team":
        k, _, stat = raw.partition(":")
        if k not in ("bat", "pit") or not stat:
            k, stat = "bat", raw
    else:
        k, stat = kind, raw
    col = queries.column(k, stat)
    return (k, stat, col) if col else None


def chart_ranges(view: str, kind: str, raw) -> list[dict]:
    """Stat ranges for a chart: ?f=HR:30:,K%::20 as on the tables (web/ranges.py), and on team
    charts with the side first, bat:HR:200: or pit:ERA::3.5. A point stays when its value, as the
    table shows it, is inside every range; either end may be empty. Bad parts are dropped, reversed
    ends swapped, a stat named twice keeps the last; at most ranges.MAX. Each range gets a field
    (f0, f1, ...) its values travel in, so the tooltip can show them."""
    found: dict = {}
    for part in (raw or "").split(","):
        bits = part.strip().rsplit(":", 2)
        got = _axis(view, kind, bits[0]) if len(bits) == 3 else None
        if not got:
            continue
        lo, hi = ranges._number(bits[1]), ranges._number(bits[2])
        if lo is None and hi is None:
            continue
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        k, stat, col = got
        key = f"{k}:{stat}" if view == "team" else stat
        found.pop(key, None)
        found[key] = {"key": key, "kind": k, "stat": stat, "column": col, "lo": lo, "hi": hi}
    out = list(found.values())[-ranges.MAX:]
    for i, r in enumerate(out):
        r["field"] = f"f{i}"
    return out


def _in_ranges(row: dict, rngs: list) -> bool:
    return all(ranges.passes({r["key"]: row.get(r["field"])}, r) for r in rngs)


def _int(args, name, default, low, high):
    try:
        return max(low, min(high, int(args.get(name, default))))
    except (TypeError, ValueError):
        return default


def _percentiles(values: np.ndarray, pool: np.ndarray, better: bool) -> np.ndarray:
    """Each value's percentile (0-100, 100 = best) within the pool."""
    ref = np.sort(pool[~np.isnan(pool)])
    out = np.full(len(values), np.nan)
    if len(ref) == 0:
        return out
    ok = ~np.isnan(values)
    below = np.searchsorted(ref, values[ok], side="left")
    above = np.searchsorted(ref, values[ok], side="right")
    pct = (below + above) / 2 / len(ref) * 100
    out[ok] = pct if better else 100 - pct
    return out


@db.cached
def cached_payload(items: tuple) -> dict:
    return chart_payload({k: v for k, v in items if v != ""})


def payload_key(args) -> tuple:
    """The cache key of a chart request. Trajectories draw on the season-by-season data, so path=1
    is the same request as split=season (turning Trajectories on must not compute it all again)."""
    keys = ("view", "kind", "x", "y", "z", "season", "to", "split", "era", "min", "team", "league", "pos",
            "age_min", "age_max", "yr_min", "yr_max", "rookie", "f")
    items = {k: args.get(k, "") for k in keys}
    if args.get("path") == "1":
        items["split"] = "season"
    return tuple(items.items())


def chart_payload(args) -> dict:
    view = "player" if args.get("view") == "player" else "team"
    kind = "pit" if args.get("kind") == "pit" else "bat"
    latest, first = queries.latest_season(), db.first_season()
    lo = _int(args, "season", latest, first, latest)
    hi = _int(args, "to", lo, first, latest)
    lo, hi = queries.span(lo, hi)
    split = args.get("split") == "season" or args.get("path") == "1"
    era = args.get("era") == "1"
    axes = {}
    for a in ("x", "y", "z"):
        got = _axis(view, kind, args.get(a, ""))
        if got:
            axes[a] = got
    if "x" not in axes or "y" not in axes:
        return {"error": "Pick two stats."}
    rngs = chart_ranges(view, kind, args.get("f"))
    # Which seasons each axis has data for (Statcast starts in 2015, and so on).
    have = {a: db.catalog(k).get(stat) for a, (k, stat, _c) in axes.items()}
    notes = []
    for a, info in have.items():
        if info and (info["first"] > hi or info["last"] < lo):
            return {"error": f"{axes[a][1]} has data for {info['first']}\u2013{info['last']} only."}
        if info and info["first"] > lo:
            notes.append(f"{axes[a][1]} starts in {info['first']}.")
    bio = _bio(args)
    if view == "player" and lo != hi and any(v not in (None, "") for v in bio):
        text = _bio_text(bio)
        notes.append(("Each dot is a season " + text + "." if split else
                      f"Only seasons {text} count: each player's total over just those seasons."))
    seasons_list = [(s, s) for s in range(lo, hi + 1)] if (split or era) else [(lo, hi)]
    if view == "team":
        rows = _team_rows(axes, seasons_list, args, era, rngs)
    else:
        rows = _player_rows(kind, axes, seasons_list, args, era, rngs)
    if era and not split and lo != hi and view == "team":
        rows = _combine_era(rows)
    if rngs and era and not split and lo != hi:
        # Era points are built season by season and then combined; a range is on the span's
        # own totals (30 HR over the span, not in one season of it).
        _span_range_values(view, kind, rows, rngs, lo, hi, args)
    rows = [r for r in rows if r["x"] is not None and r["y"] is not None and ("z" not in axes or r["z"] is not None)]
    if rngs:
        rows = [r for r in rows if _in_ranges(r, rngs)]
    if len(rows) > 20000:
        return {"error": f"That is {len(rows):,} points, more than the chart can draw well. "
                         "Narrow the seasons or raise the minimum."}
    out_axes = {}
    for a, (k, stat, c) in axes.items():
        out_axes[a] = {"key": stat, "kind": k, "label": (("Hitting " if k == "bat" else "Pitching ") + c["head"])
                       if view == "team" else c["head"], "name": c["name"],
                       "fmt": "pctl" if era else c["fmt"], "better": c["better"], "rule": c["rule"]}
    fields = ["id", "name", "team", "season", "logo", "x", "y", "z", "w", "first", "last", "lg", "fids", "lgs", "age", "yr"]
    fields += [r["field"] for r in rngs]
    return {"view": view, "kind": kind, "lo": lo, "hi": hi, "split": split, "era": era,
            "pos": args.get("pos", "") if view == "player" else "",
            "axes": out_axes, "fields": fields,
            "rows": [[r.get(f) for f in fields] for r in rows], "count": len(rows),
            "label": queries.span_label(lo, hi), "notes": notes,
            "qualified": args.get("min", "q") == "q",
            # The clubs in the chosen league in these seasons: the Team note says when a pick never played in it.
            "league_fids": queries.league_fids(lo, hi, args["league"]) if view == "player" and args.get("league") else None,
            "ranges": [{"key": r["key"], "field": r["field"], "fmt": r["column"]["fmt"], "name": r["column"]["name"],
                        "label": ((("Hitting " if r["kind"] == "bat" else "Pitching ") if view == "team" else "")
                                  + r["column"]["head"]), "lo": r["lo"], "hi": r["hi"]} for r in rngs],
            "need": _need_text(view, kind, lo, lo if split else hi, args, _rules(axes, rngs))}


def _rules(axes, rngs=()) -> set:
    """The qualifiers a player chart needs: one per axis that is a rate (each stat has its own,
    queries.RULES). A chart of counts alone still needs the usual one, or it would draw every
    player who ever batted (24,168 points for bWAR against fWAR since 2000; NOTES.md, 2026-11-12).
    A ranged rate stat adds its own, as on the tables (under Qualified it needs him qualified)."""
    need = {c["rule"] for _k, _s, c in axes.values() if c["rule"]} or {"q"}
    return need | {r["column"]["rule"] for r in rngs if r["column"]["rule"]}


def _need_text(view, kind, lo, hi, args, rules):
    if view == "team":
        return ""
    if args.get("min", "q") == "q":
        rule = "q" if "q" in rules else "s"   # q is the stricter, so it governs a mixed chart
        n = queries.need_for(kind, lo, hi, None, rule)
        unit = queries.UNITS[rule][kind]
        text = f"Qualified: {n:,} {unit}" + (" per season" if lo == hi else "")
        if rule == "s":   # Savant's stats alone: say whose rule it is
            text += f" (Savant's {queries.RULES['s'][kind][1]:g} per team game)"
        return text
    return f"At least {args.get('min')} {'PA' if kind == 'bat' else 'IP'}"


def _clean(v):
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else round(float(v), 5)


def _player_rows(kind, axes, seasons_list, args, era, rngs=()):
    """Points for the player view. With era on, every season is ranked against
    that season's qualified players, and the minimum is applied afterwards
    (per season when split, to the span's totals when combined)."""
    min_raw = args.get("min", "q")
    min_mode, min_value = ("q", 0) if min_raw == "q" else ("n", float(min_raw) if _num(min_raw) else 0)
    stats = tuple(dict.fromkeys([s for _k, s, _c in axes.values()] + [r["stat"] for r in rngs]))
    # "Qualified" is per stat: a dot needs the qualifier of every rate stat on an axis (FanGraphs'
    # 3.1 PA or 1 IP per team game, or Baseball Savant's lower one for Savant's own stats), as a
    # basketball dot needs each stat's minimum. Counts alone fall back to the first of them,
    # or bWAR against fWAR drew every hitter-season, pitchers batting included (24,168 since 2000).
    rules = _rules(axes, rngs)
    # Age filter: only the seasons in which he was that age count (a span adds up just those, so
    # "max 30" is each player's career through age 30). The era percentiles are still ranked
    # against every qualified player that season, whatever the filter shows.
    # Career year and rookie season work the same way (db.keeps).
    bio = _bio(args)
    split = len(seasons_list) > 1 and args.get("split") == "season" or args.get("path") == "1"
    out = []
    for lo, hi in seasons_list:
        # Every club, league and division he played in, for the Team highlight (in the chosen league
        # only, as the data is).
        fids, groups = queries.club_ties(kind, lo, hi, args.get("league", ""))
        lines, _info = queries.lines_for(kind, lo, hi, stats, min_mode="n", min_value=0 if lo != hi else 1,
                                         team=args.get("team", ""), league=args.get("league", ""),
                                         pos=args.get("pos", ""), age=bio,
                                         require=rules if min_mode == "q" and (not era or split or lo == hi
                                                                               and len(seasons_list) == 1) else None)
        if era:
            # The pool is every qualified player in his league group that season,
            # whatever the team, league or position filter shows.
            pools = queries.season_pools(kind, lo, stats)
            group_of = queries.player_groups(kind, lo)
            for a, (_k, stat, c) in axes.items():
                for g in {group_of.get(l["pid"], "MLB") for l in lines}:
                    members = [l for l in lines if group_of.get(l["pid"], "MLB") == g]
                    pool = pools.get(g, {}).get(stat, np.array([]))
                    mine = np.array([l.get(stat) if l.get(stat) is not None else np.nan for l in members])
                    pct = _percentiles(mine, pool, c["better"])
                    for l, p in zip(members, pct):
                        l["_" + a] = None if np.isnan(p) else float(p)
        for l in lines:
            if min_mode == "q":
                ok = all(l["ok"].get(rule, l["qualified"]) for rule in rules)
            else:
                ok = (l["have"] or 0) >= min_value
            if (not era or split or lo == hi and len(seasons_list) == 1) and not ok:
                continue
            place = db.career_year(l["pid"], lo) if lo == hi else None
            row = {"id": l["pid"], "name": l["name"], "team": l["team"], "age": l.get("age"),
                   "yr": place[0] if place else None,
                   "season": lo if lo == hi else None,
                   "first": l.get("first"), "last": l.get("last"),
                   "w": _clean(l.get("PA" if kind == "bat" else "IP")), "hv": l["have_by"],
                   "fids": fids.get(l["pid"], []), "lgs": groups.get(l["pid"], []),
                   "logo": queries.logo_url(l["team"], l.get("season")) if l["team"] != T.MULTI_TEAM else None}
            for a, (_k, stat, _c) in axes.items():
                row[a] = _clean(l.get("_" + a) if era else l.get(stat))
            for r in rngs:   # always the stat itself, never an era percentile
                row[r["field"]] = _clean(l.get(r["stat"]))
            out.append(row)
    if era and not split and len(seasons_list) > 1:
        lo, hi = seasons_list[0][0], seasons_list[-1][1]
        out = _combine_era(out)
        if min_mode == "q":
            out = [r for r in out
                   if all((r.get("hv") or {}).get(rule, 0) >= queries.need_for(kind, lo, hi, None, rule)
                          for rule in rules)]
        elif min_mode == "n":
            out = [r for r in out if (r.get("w") or 0) >= min_value]
    return out


def _age_bound(raw):
    try:
        return int(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _year_bound(raw):
    """A career-year end: 1 is his first season, -1 his last (Stathead's First ... Last, -2nd ...)."""
    n = _age_bound(raw)
    return n if n is not None and n != 0 and -40 <= n <= 40 else None


def _bio(args) -> tuple:
    """The Biographical filters as one hashable tuple for db.keeps: (age min, age max, career year
    from, career year to, rookie)."""
    rookie = args.get("rookie", "")
    return (_age_bound(args.get("age_min")), _age_bound(args.get("age_max")), _year_bound(args.get("yr_min")),
            _year_bound(args.get("yr_max")), rookie if rookie in db.ROOKIE else "")


def _nth(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _year_name(n: int) -> str:
    return _nth(n) if n > 0 else "last" if n == -1 else f"{_nth(-n)}-to-last"


def _bio_text(bio: tuple) -> str:
    """'at ages 25 to 29, from his 1st season to his 5th, in his rookie season (AL/NL)'."""
    a, b, low, high, rookie = bio
    parts = []
    if a is not None or b is not None:
        parts.append(f"at ages {a} to {b}" if a is not None and b is not None else f"at age {a} and over"
                     if a is not None else f"at age {b} and under")
    if low is not None or high is not None:
        if low is not None and low == high:
            parts.append(f"in his {_year_name(low)} season")
        elif low is not None and high is not None:
            parts.append(f"from his {_year_name(low)} season to his {_year_name(high)}")
        elif low is not None:
            parts.append(f"from his {_year_name(low)} season on")
        elif high is not None:
            parts.append(f"up to his {_year_name(high)} season")
    if rookie:
        parts.append({"1": "in his rookie season (AL/NL)", "mlb": "in his rookie season (all majors)",
                      "0": "after his rookie season (AL/NL)"}[rookie])
    return ", ".join(parts)


def _num(text):
    try:
        float(text)
        return True
    except (TypeError, ValueError):
        return False


def _team_column(k: str, stat: str, lo: int, hi: int, league: str):
    """(table, values) of one team stat over lo..hi. A club missing a season's bWAR has no total."""
    t = db.table(queries.TEAM_KIND[k], lo, hi, (stat, "PA" if k == "bat" else "IP"), league)
    col = t.cols[stat]
    if stat == "bWAR" and hi > lo:
        gaps = queries.team_gaps(k, lo, hi, league)
        col = np.array([np.nan if queries.team_key(r) in gaps else v for r, v in zip(t.ident, col)])
    return t, col


def _team_rows(axes, seasons_list, args, era, rngs=()):
    league = args.get("league", "")
    # The axes (era percentiles when era is on) and each ranged stat (always its own value).
    wanted = [(a, k, stat, c, era) for a, (k, stat, c) in axes.items()]
    wanted += [(r["field"], r["kind"], r["stat"], r["column"], False) for r in rngs]
    out = []
    for lo, hi in seasons_list:
        by_team: dict = {}
        for a, k, stat, c, ranked in wanted:
            t, col = _team_column(k, stat, lo, hi, league)
            pct = None
            if ranked:   # each club against the clubs of its league group that season
                pct = np.full(len(col), np.nan)
                group = np.array([T.league_group(r["team"], lo) for r in t.ident])
                for g in set(group):
                    m = group == g
                    pct[m] = _percentiles(col[m], col[m], c["better"])
            for i, r in enumerate(t.ident):
                key = r["teamid"] if lo != hi else r["team"]
                row = by_team.setdefault(key, {"team": r["team"], "season": r.get("last") or lo,
                                               "first": r.get("first", lo), "last": r.get("last", hi)})
                v = col[i] if pct is None else pct[i]
                row[a] = _clean(v)
                if k == "bat":
                    row["w"] = _clean(t.cols["PA"][i])
        for key, row in by_team.items():
            code, season = row["team"], row["season"]
            if league and T.league(code, season) != league and T.division(code, season) != league:
                continue
            out.append({"id": key if isinstance(key, int) else code, "name": T.team_name(code, season),
                        "lg": T.league_name(code, season),
                        "team": code, "season": lo if lo == hi else None, "first": row["first"],
                        "last": row["last"], "logo": queries.logo_url(code, season), "w": row.get("w"),
                        **{a: row.get(a) for a in axes}, **{r["field"]: row.get(r["field"]) for r in rngs}})
    return out


def _span_range_values(view, kind, rows, rngs, lo, hi, args):
    """Era-adjusted over a span, one point each: put the span's own totals of each ranged stat on
    it (the combined point kept a single season's). Players by id, over the same league and ages;
    clubs by their code over the seasons they had it (relocated clubs are separate points)."""
    league = args.get("league", "")
    if view == "player":
        lines, _info = queries.lines_for(kind, lo, hi, tuple(r["stat"] for r in rngs), min_mode="n", min_value=0,
                                         league=league, age=_bio(args))
        by = {l["pid"]: l for l in lines}
        for row in rows:
            line = by.get(row["id"])
            for r in rngs:
                row[r["field"]] = _clean(line.get(r["stat"])) if line else None
        return
    for row in rows:
        first, last = row.get("first") or lo, row.get("last") or hi
        for r in rngs:
            t, col = _team_column(r["kind"], r["stat"], first, last, league)
            hit = [i for i, ident in enumerate(t.ident) if ident.get("team") == row["team"]]
            row[r["field"]] = _clean(col[hit[0]]) if hit else None


def _combine_era(rows):
    """Season percentiles -> one point per player or team, weighted by PA (or IP)."""
    groups: dict = {}
    for r in rows:
        g = groups.setdefault(r["id"], {**r, "_n": {}, "_d": {}, "_hv": {}, "_f": set(), "_g": set(),
                                        "first": r["season"], "last": r["season"]})
        g["_f"].update(r.get("fids") or [])
        g["_g"].update(r.get("lgs") or [])
        w = r.get("w") or 1.0
        for rule, have in (r.get("hv") or {}).items():
            g["_hv"][rule] = g["_hv"].get(rule, 0.0) + have
        for a in ("x", "y", "z"):
            if r.get(a) is not None:
                g["_n"][a] = g["_n"].get(a, 0.0) + r[a] * w
                g["_d"][a] = g["_d"].get(a, 0.0) + w
        g["_w"] = g.get("_w", 0.0) + (r.get("w") or 0.0)
        if (r["season"] or 0) >= (g["last"] or 0):
            g.update(team=r["team"], logo=r["logo"], name=r["name"], last=r["season"], lg=r.get("lg"),
                     age=r.get("age"))
        g["first"] = min(g["first"], r["season"])
    out = []
    for g in groups.values():
        row = {k: v for k, v in g.items() if not k.startswith("_")}
        for a in ("x", "y", "z"):
            row[a] = round(g["_n"][a] / g["_d"][a], 2) if g["_d"].get(a) else None
        row["season"] = None
        row["w"] = round(g.get("_w", 0.0), 1)
        row["hv"] = g["_hv"]
        if g["_f"]:
            row["fids"] = sorted(g["_f"])
        if g["_g"]:
            row["lgs"] = sorted(g["_g"])
        out.append(row)
    return out


# ---------- compare ----------

COMPARE_STATS = {
    "bat": ["G", "PA", "HR", "R", "RBI", "SB", "AVG", "OBP", "SLG", "OPS", "OPS+", "BB%", "K%", "ISO", "wOBA",
            "wRC+", "Batting", "BaseRunning", "Fielding", "WAR", "bWAR"],
    "pit": ["W", "L", "G", "GS", "SV", "IP", "SO", "ERA", "WHIP", "K%", "BB%", "K-BB%", "HR/9", "FIP",
            "xFIP", "SIERA", "ERA+", "ERA-", "WAR", "bWAR"],
}


# Whole careers by age under the board: (stat, title, shown as a percentage).
COMPARE_TRENDS = {
    "bat": [("WAR", "fWAR by age", False), ("wRC+", "wRC+ by age", False), ("HR", "Home runs by age", False)],
    "pit": [("WAR", "fWAR by age", False), ("ERA+", "ERA+ by age", False), ("K-BB%", "K-BB% by age", True)],
}
# A rate from less playing time than this is left off its chart (a 300 wRC+ from five September trips).
COMPARE_TREND_FLOOR = {"bat": ("PA", 100), "pit": ("IP", 20)}


def compare(pids, kind, lo, hi) -> dict:
    """The Compare page: the board (web/compareboard.py), its picks and the charts under it.
    Called by the view, inside a request: it makes the links the board carries."""
    from flask import current_app, url_for

    stats = tuple(COMPARE_STATS[kind])
    t = db.table(kind, lo, hi, stats)
    index = {r["pid"]: i for i, r in enumerate(t.ident)}
    people = queries.people()
    players, values = [], {s: [] for s in stats}
    for pid in pids:
        p = people.get(pid)
        if p is None:
            continue
        i = index.get(pid)
        players.append({"pid": pid, "name": p["name"], "mlbam": p["mlbam"],
                        "span": f"{t.ident[i].get('first', lo)}\u2013{t.ident[i].get('last', hi)}" if i is not None and lo != hi else str(lo),
                        "team": t.ident[i]["team"] if i is not None else None, "missing": i is None})
        for s in stats:
            v = t.cols[s][i] if i is not None else np.nan
            values[s].append(None if np.isnan(v) else float(v))
    columns = [c for c in (queries.column(kind, s) for s in stats) if c is not None]
    what = "hitting" if kind == "bat" else "pitching"
    url_with = current_app.jinja_env.globals["url_with"]
    entries = []
    for pl in players:
        first, _, last = pl["span"].partition("\u2013")
        team = None
        if pl["missing"]:
            meta = f"No {what} in {queries.span_label(lo, hi).lower() if lo != hi else lo}"
        elif lo != hi:
            meta = first if first == last else pl["span"]
        elif pl["team"] == T.MULTI_TEAM:
            meta = "2+ teams"
        else:
            meta = ""
            team = {"text": pl["team"], "logo": queries.logo_url(pl["team"], lo),
                    "href": url_for("site.team", code=pl["team"], season=lo)}
        entries.append({"name": pl["name"], "href": url_for("site.player", pid=pl["pid"]),
                        "remove": url_with(p=",".join(str(other["pid"]) for other in players if other is not pl)),
                        "photo": _compare_photo(pl["pid"]), "meta": meta, "team": team,
                        "hof": honors.hall(pl["pid"])})
    # Under the stats: what each has won over his whole career, whatever span is on show.
    won = honors.board_rows([pl["pid"] for pl in players], [people[pl["pid"]]["last"] for pl in players])
    honored = won or any(entry["hof"] for entry in entries)
    board = compareboard.build(
        entries,
        [{"head": c["head"], "name": c["name"], "better": c["better"], "values": values[c["key"]],
          "texts": [fmt.fmt(v, c["fmt"], c["key"]) for v in values[c["key"]]]} for c in columns] + won,
        sub=f"{'Batting' if kind == 'bat' else 'Pitching'} \u00b7 {queries.span_label(lo, hi)}",
        note="Green: the best in its row. Bars: each number against the row's largest. Totals and rates over the chosen seasons."
             + (" Honors are career totals; a dash is an award not yet given in his day." if won else ""),
        source="Data: FanGraphs, Baseball-Reference (bWAR" + (", Hall of Fame), MLB (awards)" if honored else ")")) if entries else None
    ages, trends = _compare_trends(players, kind)
    return {"board": board, "ages": ages, "trends": trends,
            "trend_floor": "{1} {0}".format(*COMPARE_TREND_FLOOR[kind])}


def _compare_photo(pid):
    """A face for the board: his headshot kept on this server (pipeline/headshots.py), else none
    and the board shows his initials. Not a Commons photo (a row with a source page): it needs the
    credit line that only the player page carries, and the Share image could not carry it."""
    photo = queries.photos().get(pid)
    return photo["url"] if photo and not photo["page"] else None


def _compare_trends(players, kind):
    """(ages, [(title, series, percent)]): each pick's seasons by his age, whole career whatever
    span the board shows, so Ruth and Judge share an axis."""
    counted, floor = COMPARE_TREND_FLOOR[kind]
    stats = tuple(dict.fromkeys([stat for stat, _, _ in COMPARE_TRENDS[kind]] + [counted]))
    careers = []
    for pl in players:
        found = db.rows("SELECT season, i, age FROM rows WHERE pid = ? AND kind = ? AND season > 0 ORDER BY season",
                        pl["pid"], kind)
        careers.append({int(r["age"]): queries._row_values(kind, r["season"], r["i"], stats) for r in found if r["age"]})
    seen = sorted({age for career in careers for age in career})
    if not seen:
        return [], []
    ages = list(range(seen[0], seen[-1] + 1))
    trends = []
    for stat, title, percent in COMPARE_TRENDS[kind]:
        rate = queries.rule_of(stat, kind) is not None
        series = []
        for number, (pl, career) in enumerate(zip(players, careers)):
            line = [None if age not in career or (rate and (career[age].get(counted) or 0) < floor) else career[age].get(stat)
                    for age in ages]
            series.append((pl["name"], compareboard.COLORS[number], line))
        if any(value is not None for _, _, line in series for value in line):
            trends.append((title, series, percent))
    return [str(age) for age in ages], trends
