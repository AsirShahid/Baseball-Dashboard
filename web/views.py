"""Page routes."""
from __future__ import annotations

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for

from pipeline import teams as T

from . import charts, db, honors, ledger, queries, ranges, tables

bp = Blueprint("site", __name__)
KINDS = {"bat": "Batting", "pit": "Pitching"}


@bp.before_request
def need_database():
    if request.endpoint in ("site.health",):
        return None
    if not db.available():
        return render_template("message.html", title="Building the database",
                               text="The stats database is being built. Try again in a few minutes."), 503
    return None


@bp.route("/healthz")
def health():
    return {"ok": db.available(), "latest": db.latest() if db.available() else None}


def _int(name: str, default: int, low: int = 0, high: int = 100_000) -> int:
    try:
        return max(low, min(high, int(request.args.get(name, default))))
    except (TypeError, ValueError):
        return default


def _choice(name: str, options, default):
    value = request.args.get(name, default)
    return value if value in options else default


def _span():
    """(lo, hi) from ?season= and ?to= (or ?span=career)."""
    latest = queries.latest_season()
    first = db.first_season()
    if request.args.get("span") == "career":
        return first, latest
    lo = _int("season", latest, first, latest)
    hi = _int("to", lo, first, latest)
    return queries.span(lo, hi)


def _kind():
    return _choice("kind", KINDS, "bat")


def _min(kind):
    """('q', 0) for Qualified, else ('n', number)."""
    raw = request.args.get("min", "q")
    if raw == "q":
        return "q", 0
    try:
        value = max(0.0, min(20000.0, float(raw)))
        return "n", int(value) if value.is_integer() else value
    except ValueError:
        return "q", 0


# FanGraphs' minimum PA/IP ladder, the same for both and for seasons and spans
# (with "Qualified", 62 options): fine steps to 250, 50s to 1,000, 500s to 10,000.
LADDER = [0, 1, 5, 10] + list(range(20, 251, 10)) + list(range(300, 1001, 50)) + list(range(1500, 10001, 500))


def min_options(kind: str, span: bool, value=None) -> list:
    options = list(LADDER)
    if value is not None and value not in options:
        options = sorted(set(options) | {value})
    return options


@bp.route("/")
def home():
    if any(key in request.args for key in ("view", "x_stat", "p_x_stat", "season_end", "x_type",
                                           "player_type")):
        return redirect(url_for("site.chart", **charts.legacy_args(request.args)), 301)
    season = _int("season", queries.latest_season(), db.first_season(), queries.latest_season())
    fav_code = current_app.config["FAVORITE_TEAM"]
    fav = queries.team_page(fav_code, season, "standard", "standard") if fav_code else None
    return render_template("home.html", season=season, leaders=queries.leaders(season),
                           standings=queries.standings(season), fav=fav, meta=db.meta())


@bp.route("/standings")
def standings():
    season = _int("season", queries.latest_season(), db.first_season(), queries.latest_season())
    return render_template("standings.html", season=season, groups=queries.standings(season),
                           other=T.other_leagues(season))


@bp.route("/players")
def players():
    kind = _kind()
    lo, hi = _span()
    mode = _choice("mode", queries.MODES[kind], "standard")
    min_mode, min_value = _min(kind)
    team = request.args.get("team", "")
    league = _choice("league", ("", "AL", "NL"), "")
    pos = request.args.get("pos", "")
    # Stat ranges (?f=HR:30:,K%::20): ranges.py; a stat the view lacks becomes a column.
    filters, cols = ranges.apply(request.args.get("f"), kind, queries.columns(kind, mode))
    cols = _sort_column(cols, ranges.columns_for(kind))
    keep = (lambda line: all(ranges.passes(line, flt, min_mode == "q") for flt in filters)) if filters else None
    lines, cols, sort, info = queries.player_table(kind, lo, hi, mode, min_mode, min_value, team, league,
                                                   pos, request.args.get("sort", ""), cols=cols, keep=keep)
    # Sorted again here so ?dir= and the name, team and age columns sort every page (tables.py).
    asked = request.args.get("sort", "")
    extra = {"name", "team", "age" if lo == hi else "first"}
    if asked in extra:
        sort = asked
    desc = tables.direction(next((c["better"] for c in cols if c["key"] == sort), sort not in extra))
    rule = queries.sort_rule(cols, sort)
    lines = tables.ordered(lines, sort, desc, lambda line: bool(rule) and rule in line["fails"],
                           text=sort in ("name", "team"))
    lines, find = tables.find(lines)
    pg = tables.page(lines)
    shown = int(min_value) if min_mode == "n" and float(min_value).is_integer() else min_value
    options = min_options(kind, lo != hi, shown if min_mode == "n" else None)
    clubs = sorted({(code, r["name"]) for s in range(lo, hi + 1)
                    for code, r in queries.team_seasons(s).items()}, key=lambda x: x[1])
    return render_template("players.html", kind=kind, lo=lo, hi=hi, mode=mode, modes=queries.MODES[kind],
                           lines=pg["rows"], pg=pg, find=find, asc=not desc, cols=cols, sort=sort, info=info,
                           min_mode=min_mode,
                           min_value=min_value, min_options=options, team=team, league=league, pos=pos,
                           positions=queries.POSITIONS if kind == "bat" else queries.ROLES, clubs=clubs,
                           kinds=KINDS, lg=queries.league_range(kind, lo, hi, tuple(c["key"] for c in cols), league),
                           filters=filters, filter_groups=ranges.groups_for(kind),
                           filter_default=sort if sort in ranges.columns_for(kind) else "WAR",
                           sort_extras=[("name", "Player"), ("team", "Team"), ("age", "Age") if lo == hi else ("first", "First season")])


def _sort_column(cols: list[dict], known: dict) -> list[dict]:
    """Sort by (?sort=, Stathead's "Sort By"): any stat in the catalog, not only the view's own. One
    the view lacks joins the table as a column, as a stat range's does (ranges.apply)."""
    asked = request.args.get("sort", "")
    if asked in known and not any(c["key"] == asked for c in cols):
        cols = cols + [known[asked]]
    return cols


@bp.route("/teams")
def teams():
    kind = _kind()
    lo, hi = _span()
    mode = _choice("mode", queries.TEAM_MODES[kind], "standard")
    league = _choice("league", ("", "AL", "NL"), "")
    filters, cols = ranges.apply(request.args.get("f"), kind, queries.columns(kind, mode), team=True)
    cols = _sort_column(cols, {k: c for k, c in ranges.columns_for(kind, team=True).items() if c.get("group") != "record"})
    keep = (lambda line: all(ranges.passes(line, flt) for flt in filters)) if filters else None
    lines, cols, sort = queries.team_table(kind, lo, hi, mode, league, request.args.get("sort", ""),
                                           cols=cols, keep=keep)
    if request.args.get("sort") in ("name", "l"):
        sort = request.args["sort"]
    better = next((c["better"] for c in cols if c["key"] == sort), sort not in ("name", "l"))
    desc = tables.direction(better)
    lines = tables.ordered(lines, sort, desc, text=sort == "name")
    lines, find = tables.find(lines)
    pg = tables.page(lines)
    return render_template("teams.html", kind=kind, lo=lo, hi=hi, mode=mode, modes=queries.TEAM_MODES[kind],
                           lines=pg["rows"], pg=pg, find=find, asc=not desc, cols=cols, sort=sort,
                           league=league, kinds=KINDS,
                           lg=queries.team_league_row(kind, lo, hi, tuple(c["key"] for c in cols), league),
                           filters=filters, filter_groups=ranges.groups_for(kind, team=True),
                           filter_default=sort if sort in ranges.columns_for(kind, team=True) else "WAR",
                           sort_extras=[("name", "Team")])


_LADDER = [*range(20, 251, 10), *range(300, 1001, 50), *range(1500, 10001, 500)]


def _career_charts(info: dict, main, pkind: str):
    """Links from a player page to the chart explorer set to his whole career: his seasons, hitters
    at his position (or pitchers), qualified, with him highlighted. None when he has no table."""
    if not main or not main["rows"]:
        return None
    seasons = [r["season"] for r in main["rows"]]
    lo, hi = min(seasons), max(seasons)
    base = {"view": "player", "season": lo, "find": info["name"]}
    if hi != lo:
        base["to"] = hi
    # No Position filter: the chart opens on every hitter (or pitcher) and he is highlighted; the
    # reader can narrow to his position from the chart.
    if pkind == "pit":
        base["kind"] = "pit"
    who = "pitcher" if pkind == "pit" else "hitter"
    # Over his seasons, the multi-season qualified cut; below it he would not be on the chart.
    unit = "IP" if pkind == "pit" else "PA"
    need = queries.need_for(pkind, lo, hi)
    have = main["facts"]["weight"] or 0
    if have < need:
        base["min"] = max([n for n in _LADDER if n <= have] or [_LADDER[0]])
    links = []
    for title, x, y in charts.PRESETS[pkind]:
        links.append({"title": title, "url": url_for("site.chart", **base, x=x, y=y)})
    return {"lo": lo, "hi": hi, "who": who, "unit": unit, "links": links, "url": links[0]["url"],
            "lowered": base.get("min")}



def pct_default(rows: list[dict], latest: int, span) -> str:
    """Where the percentile card opens. A picked span; a retired player's career; otherwise his
    latest season with Baseball Savant's percentile-rank workload (2.1 PA or 1.25 batters faced per
    team game: row["regular"]), else his latest season. Not his latest qualified season: few
    pitchers reach 1 IP per team game now, so Michael Soroka (116 IP in 2026) opened on 2019."""
    seasons = [r["season"] for r in rows]
    if span:
        return "span"
    if not seasons:
        return ""
    if max(seasons) < latest and len(seasons) > 1:
        return "career"
    regular = [r["season"] for r in rows if r["regular"]]
    return str(max(regular) if regular else max(seasons))


@bp.route("/player/<int:pid>")
def player(pid: int):
    info = queries.player_info(pid)
    if info is None:
        abort(404)
    bmode = _choice("bmode", queries.MODES["bat"], "standard")
    pmode = _choice("pmode", queries.MODES["pit"], "standard")
    batting = queries.player(pid, "bat", bmode) if info["has_bat"] else None
    pitching = queries.player(pid, "pit", pmode) if info["has_pit"] else None
    order = ["pit", "bat"] if info["primary"] == "pit" else ["bat", "pit"]
    main = pitching if info["primary"] == "pit" and pitching else (batting or pitching)
    pkind = "pit" if main is pitching else "bat"
    # A span of his seasons, picked by tapping two seasons in a table (?from=&to=).
    played = sorted({r["season"] for t in (batting, pitching) if t for r in t["rows"]})
    span = None
    lo_raw, hi_raw = request.args.get("from", ""), request.args.get("to", "")
    if played and lo_raw.isdigit() and hi_raw.isdigit():
        lo, hi = sorted((int(lo_raw), int(hi_raw)))
        lo, hi = max(lo, played[0]), min(hi, played[-1])
        if lo <= hi:
            span = (lo, hi)
    span_rows = {}
    if span:
        for kind, table, mode in (("bat", batting, bmode), ("pit", pitching, pmode)):
            if table:
                span_rows[kind] = queries.player_span(pid, kind, mode, span[0], span[1])
                if span_rows[kind]:
                    inside = tuple((season, group) for season, group in table["pairs"] if span[0] <= season <= span[1])
                    span_rows[kind]["league"] = queries.league_over(kind, inside, tuple(c["key"] for c in table["cols"]))
    pct_seasons = [r["season"] for r in reversed(main["rows"])] if main else []
    choice = request.args.get("pseason", "") or pct_default(main["rows"] if main else [], queries.seasons()[0], span)
    pct = None
    if pct_seasons:
        seasons = sorted(pct_seasons)
        if choice == "career":
            pct = queries.percentiles(pid, pkind, seasons[0], seasons[-1])
            if pct:
                pct = {**pct, "label": "Career"}
        elif choice == "span" and span:
            pct = queries.percentiles(pid, pkind, span[0], span[1])
            if pct:
                pct = {**pct, "label": f"{span[0]}\u2013{span[1]}"}
        if pct is None:
            season = int(choice) if choice.isdigit() and int(choice) in pct_seasons else pct_seasons[0]
            choice = str(season)
            pct = queries.percentiles(pid, pkind, season)
    career = _career_charts(info, main, pkind)
    return render_template("player.html", p=info, batting=batting, pitching=pitching, order=order, career=career,
                           honors=honors.of(pid), ledger=ledger.of(pid),
                           bmode=bmode, pmode=pmode, modes=queries.MODES, main=main, pkind=pkind,
                           pct=pct, pct_seasons=pct_seasons, pchoice=choice, span=span, span_rows=span_rows)


@bp.route("/team/<code>")
def team(code: str):
    code = code.upper() if code.upper() in T.TEAM_FULL_NAME or len(code) <= 3 else code
    season = request.args.get("season")
    rows = db.rows("SELECT season, team, teamid FROM team_seasons WHERE team = ? ORDER BY season DESC", code)
    if not rows:
        abort(404)
    if season is None:
        season = rows[0]["season"]
    else:
        try:
            season = int(season)
        except ValueError:
            abort(404)
        if not any(r["season"] == season for r in rows):
            # Same franchise under another code that season (Brooklyn -> Los Angeles).
            other = db.one("SELECT team FROM team_seasons WHERE teamid = ? AND season = ?", rows[0]["teamid"], season)
            if other:
                return redirect(url_for("site.team", code=other["team"], season=season))
            season = rows[0]["season"]
    bmode = _choice("bmode", queries.MODES["bat"], "standard")
    pmode = _choice("pmode", queries.MODES["pit"], "standard")
    page = queries.team_page(code, season, bmode, pmode)
    if page is None:
        abort(404)
    return render_template("team.html", t=page, season=season, bmode=bmode, pmode=pmode,
                           modes=queries.MODES, seasons_here=[r["season"] for r in rows])


@bp.route("/compare")
def compare():
    pids = []
    for part in request.args.get("p", "").split(","):
        if part.strip().isdigit() and int(part) not in pids:
            pids.append(int(part))
    pids = pids[:4]
    kind = _kind()
    lo, hi = _span() if request.args.get("season") or request.args.get("span") else (db.first_season(), queries.latest_season())
    data = charts.compare(pids, kind, lo, hi) if pids else None
    return render_template("compare.html", pids=pids, kind=kind, lo=lo, hi=hi, data=data, kinds=KINDS)


@bp.route("/chart")
def chart():
    menus = {k: [[title, [[c["key"], c["name"], c["fmt"], c["better"], c["head"]] for c in cols]]
                 for title, cols in queries.stat_menu(k)] for k in ("bat", "pit")}
    latest = queries.latest_season()
    teams_now = sorted(((code, r["name"], r["teamid"]) for code, r in queries.team_seasons(latest).items()),
                       key=lambda x: x[1])
    return render_template("chart.html", state=charts.chart_state(request.args), menus=menus,
                           presets=charts.PRESETS, teams_now=teams_now, colors=charts.team_colors())


@bp.route("/api/chart")
def chart_data():
    return jsonify(charts.cached_payload(charts.payload_key(request.args)))


@bp.route("/api/chart/find")
def chart_find():
    latest, first = queries.latest_season(), db.first_season()
    lo = charts._int(request.args, "season", latest, first, latest)
    lo, hi = queries.span(lo, charts._int(request.args, "to", lo, first, latest))
    return jsonify({"players": queries.chart_find(request.args.get("q", "")[:60], lo, hi)})


@bp.route("/api/search")
def search():
    return jsonify(queries.search(request.args.get("q", "")[:60]))


@bp.route("/about")
def about():
    return render_template("about.html", meta=db.meta())
