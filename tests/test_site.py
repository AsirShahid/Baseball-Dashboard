"""Site tests on real FanGraphs data for 1955 and 2024 (tests/fixtures, gzip CSVs).

The fixtures are built into a database once per run; no network is used.
"""
from __future__ import annotations

import gzip
import math
import re
from html import unescape
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT))

JUDGE, OHTANI, SOTO, CHISHOLM, SKUBAL = 15640, 19755, 20123, 20454, 22267
TUCKER = 18345   # Kyle Tucker, 2024: 339 PA


@pytest.fixture(scope="session")
def data_root(tmp_path_factory):
    from pipeline import build
    out = tmp_path_factory.mktemp("data")
    build.build(FIXTURES, FIXTURES, out, FIXTURES / "bwar", FIXTURES / "savant", FIXTURES / "photos")
    return out


@pytest.fixture(scope="session")
def app(data_root):
    from web import create_app
    app = create_app(data_root)
    app.config["TESTING"] = True
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture(scope="session")
def con(data_root):
    c = sqlite3.connect(data_root / "baseball.sqlite")
    c.row_factory = sqlite3.Row
    return c


def page(client, url, status=200):
    if url.startswith(("/players", "/teams")) and "per=" not in url:   # every row on one page
        url += ("&" if "?" in url else "?") + "per=1000"
    response = client.get(url)
    assert response.status_code == status, (url, response.status_code)
    return response.get_data(as_text=True)


def rows(html):
    return len(re.findall(r'<tr data-name="', html))


# ---------- the build ----------

def test_build_stores_every_season_and_stat(con):
    kinds = dict(con.execute("SELECT kind, COUNT(DISTINCT season) FROM rows GROUP BY kind").fetchall())
    assert kinds == {"bat": 3, "pit": 3, "tbat": 2, "tpit": 2, "sbat": 2, "spit": 2,   # 3 = 1955, 2024, career
                     "lbat": 2, "lpit": 2}                                           # league averages
    stats = {r[0] for r in con.execute("SELECT stat FROM catalog WHERE kind = 'bat'")}
    assert {"wRC+", "WAR", "Barrel%", "O-Swing%", "AVG"} <= stats and "playerid" not in stats
    assert con.execute("SELECT fmt FROM catalog WHERE kind='bat' AND stat='K%'").fetchone()[0] == "pct1"
    assert con.execute("SELECT lower FROM catalog WHERE kind='pit' AND stat='ERA'").fetchone()[0] == 1
    assert con.execute("SELECT counting FROM catalog WHERE kind='bat' AND stat='HR'").fetchone()[0] == 1


def test_innings_are_true_innings(app):
    from web import db
    with app.app_context():
        t = db.table("pit", 2024, 2024, ("IP", "ER", "ERA"))
        i = next(i for i, r in enumerate(t.ident) if r["pid"] == SKUBAL)
        assert t.cols["IP"][i] == pytest.approx(192.0)
        # A notation value like 177.2 must mean 177 2/3.
        from pipeline.build import true_innings
        assert true_innings(np.array([177.2]))[0] == pytest.approx(177 + 2 / 3)


def test_records_and_franchise_codes(con):
    nyy = con.execute("SELECT w, l, league, division FROM team_seasons WHERE season=2024 AND team='NYY'").fetchone()
    assert tuple(nyy) == (94, 68, "AL", "AL East")
    bro = con.execute("SELECT name, league, division FROM team_seasons WHERE season=1955 AND team='BRO'").fetchone()
    assert tuple(bro) == ("Brooklyn Dodgers", "NL", None)
    # The 1955 Milwaukee Braves share FanGraphs' MIL code with the Brewers; teamid splits them.
    assert con.execute("SELECT COUNT(*) FROM team_seasons WHERE season=1955 AND team='MLN'").fetchone()[0] == 1


# ---------- qualifying ----------

def ids(kind, season):
    with gzip.open(FIXTURES / f"qualified_{kind}_stats" / f"{season}.ids.gz", "rt") as h:
        return {int(float(x)) for x in h.read().split()}


@pytest.mark.parametrize("season", [1955, 2024])
def test_qualified_matches_fangraphs_lists(app, season):
    from web import queries
    with app.app_context():
        for kind, name in (("bat", "batting"), ("pit", "pitching")):
            lines, _ = queries.lines_for(kind, season, season, ("WAR",), min_mode="n", min_value=0)
            assert {l["pid"] for l in lines if l["qualified"]} == ids(name, season), (kind, season)


def test_need_is_rounded_like_mlb(app):
    from web import queries
    with app.app_context():
        assert queries.need_for("bat", 2024, 2024, 162) == 502
        assert queries.need_for("bat", 2024, 2024, 60) == 186
        assert queries.need_for("bat", 2024, 2024, 156) == 484
        assert queries.need_for("pit", 2024, 2024, 162) == 162
        # Over a span: FanGraphs' 1,000 PA, or the sum of the season minimums when that is lower
        # (the fixtures hold only 1955 and 2024).
        both = math.floor(3.1 * (queries.season_games(1955) + 162) + 0.5)
        assert queries.need_for("bat", 1955, 2024) == min(1000, both) and both < 1000


def test_counts_have_no_minimum_but_rates_do(app):
    from web import queries
    with app.app_context():
        assert queries.rule_of("HR", "bat") is None and queries.rule_of("WAR", "pit") is None
        assert queries.rule_of("AVG", "bat") == "q" and queries.rule_of("ERA", "pit") == "q"
        boards = {b["stat"]: b for b in queries.leaders(2024)["bat"]}
        assert boards["HR"]["rows"][0]["pid"] == JUDGE and boards["HR"]["rows"][0]["HR"] == 58
        assert not boards["HR"]["qualified"] and boards["AVG"]["qualified"]
        assert all(l["qualified"] for l in boards["AVG"]["rows"])


# ---------- per-stat qualifiers: FanGraphs' and Baseball Savant's ----------

def savant_ids(kind, season):
    """Players on Baseball Savant's percentile-rank list for a season (MLBAM ids, saved from the site:
    its 'Qualifiers: 2.1 PA per team game for batters, 1.25 PA per team game for pitchers')."""
    with gzip.open(FIXTURES / "savant_qualified" / f"{season}.{kind}.ids.gz", "rt") as h:
        return {int(x) for x in h.read().split()}


def test_savant_qualifier_matches_savants_list(app):
    from web import db, queries
    with app.app_context():
        people = queries.people()
        for kind, sv_kind in (("bat", "batter"), ("pit", "pitcher")):
            t = db.table(kind, 2024, 2024, ("PA" if kind == "bat" else "IP",))
            _need, _have, ok = queries.qualifying(kind, t, "s")
            mine = {people[r["pid"]]["mlbam"] for i, r in enumerate(t.ident) if ok[i]}
            assert mine == savant_ids(sv_kind, 2024), kind
        # Kyle Tucker 2024: 339 PA, and his club's own 161 games would have let him in (2.1 x 161);
        # Savant prorates by the 162-game schedule, as FanGraphs' own rule does not.
        t = db.table("bat", 2024, 2024, ("PA",))
        i = next(i for i, r in enumerate(t.ident) if r["pid"] == TUCKER)
        assert t.cols["PA"][i] == 339 and not queries.qualifying("bat", t, "s")[2][i]


def test_each_stat_takes_its_sites_qualifier(app):
    from web import queries
    with app.app_context():
        rule = queries.rule_of
        assert rule("HR", "bat") is None and rule("bWAR", "bat") is None and rule("SV", "pit") is None
        assert rule("wRC+", "bat") == "q" and rule("EV", "bat") == "q" and rule("Barrel%", "pit") == "q"
        assert rule("Whiff%", "bat") == "s" and rule("Sweet-Spot%", "bat") == "s" and rule("Sprint", "bat") == "s"
        # xwOBA is FanGraphs' for hitters and Savant's for pitchers (pipeline/savant.PITCHER_SHOWN).
        assert rule("xwOBA", "bat") == "q" and rule("xwOBA", "pit") == "s" and rule("Chase%", "pit") == "s"
        # Savant prorates by the schedule, exactly: 341 PA and 203 batters faced of 162, 126 PA of 60.
        assert queries.need_for("bat", 2024, 2024, 161, "s") == 341
        assert queries.need_for("pit", 2024, 2024, 161, "s") == 203
        assert queries.need_for("bat", 2024, 2024, 161, "q") == 499        # FanGraphs' own: his club's 161 games
        assert queries.scheduled_games(2024) == 162
        # Over a span the same share of FanGraphs' 1,000 PA / 300 IP cut as the season floor of that rule.
        both = math.ceil(2.1 * (queries.scheduled_games(1955) + 162))
        assert queries.need_for("bat", 1955, 2024, None, "s") == min(677, both)
        assert queries.need_for("pit", 1955, 2024, None, "s") <= 375
        assert queries._round_need("s", 2.1 * 100) == 210                   # not 211 from 210.00000000000003


def test_chart_dot_needs_every_axis_qualifier(client):
    bat = lambda **kw: client.get("/api/chart?" + "&".join(f"{k}={v}" for k, v in
                                  dict(view="player", kind="bat", season=2024, **kw).items())).get_json()
    q_count = len(ids("batting", 2024))
    only_s = bat(x="Whiff%", y="Chase%")
    assert only_s["axes"]["x"]["rule"] == "s" and only_s["count"] == len(savant_ids("batter", 2024))
    assert only_s["need"].startswith("Qualified: 341 PA per season") and "Savant" in only_s["need"]
    assert bat(x="wRC%2B", y="Whiff%")["count"] == q_count                  # one FanGraphs stat: the stricter bar governs
    assert bat(x="Whiff%", y="HR")["count"] == only_s["count"]              # a count adds no bar of its own
    assert bat(x="HR", y="SB")["count"] == q_count                          # counts alone: still qualified (Nov 12)
    assert bat(x="Whiff%", y="Chase%", z="Sprint")["count"] == only_s["count"]   # the third stat is held to its rule too
    pit = lambda **kw: client.get("/api/chart?" + "&".join(f"{k}={v}" for k, v in
                                  dict(view="player", kind="pit", season=2024, **kw).items())).get_json()
    relievers = pit(x="Whiff%", y="Chase%")
    assert relievers["count"] == len(savant_ids("pitcher", 2024)) and "203 batters faced" in relievers["need"]
    assert pit(x="FIP", y="ERA")["count"] == len(ids("pitching", 2024))
    assert pit(x="xwOBA", y="ERA")["count"] == len(ids("pitching", 2024))   # Savant's xwOBA beside FanGraphs' ERA


def test_era_percentile_of_a_savant_stat_is_ranked_among_savants_qualifiers(client, app):
    from web import db, queries
    rows = _chart(client, view="player", kind="bat", x="Chase%", y="Whiff%", season=2024, era=1)
    assert len(rows) == len(savant_ids("batter", 2024))
    judge = next(r for r in rows if r["id"] == JUDGE)
    with app.app_context():
        t = db.table("bat", 2024, 2024, ("Chase%", "PA"))
        _n, _h, ok = queries.qualifying("bat", t, "s")
        pool = np.sort(t.cols["Chase%"][ok & ~np.isnan(t.cols["Chase%"])])
        mine = t.cols["Chase%"][next(i for i, r in enumerate(t.ident) if r["pid"] == JUDGE)]
    below = 1 - (np.searchsorted(pool, mine, "left") + np.searchsorted(pool, mine, "right")) / 2 / len(pool)  # lower is better
    assert math.isclose(judge["x"], below * 100, abs_tol=1e-3)


def test_tables_follow_each_columns_qualifier(app):
    from web import queries
    with app.app_context():
        lines, cols, _sort, info = queries.player_table("bat", 2024, 2024, "statcast", "q", 0, "", "", "", "Barrel%")
        both = {c["rule"] for c in cols if c["rule"]}
        assert both == {"q", "s"} and set(info["rules"]) == {"q", "s"}
        assert len(lines) == len(savant_ids("batter", 2024))                 # listed when any rate stat's bar is met
        short = [l for l in lines if "q" in l["fails"] and "s" not in l["fails"]]
        assert short and all(not l["qualified"] and l["ok"]["s"] for l in short)
        # sorted by a FanGraphs stat, those short of 502 PA go last whatever their value
        order = [("q" in l["fails"]) for l in lines]
        assert order == sorted(order)
        # Savant discipline view: every rate column is Savant's, so the 3.1 bar never applies.
        sv, _c, _s, _i = queries.player_table("bat", 2024, 2024, "savant", "q", 0, "", "", "", "Whiff%")
        assert len(sv) == len(savant_ids("batter", 2024)) and all("q" not in l["fails"] for l in sv)


def test_player_percentiles_rank_savant_stats_among_savants_qualifiers(app, client):
    from web import queries
    with app.app_context():
        p = queries.percentiles(JUDGE, "bat", 2024)
    assert p["pool"] == len(ids("batting", 2024))                           # FanGraphs' stats: 502 PA
    assert p["savant"]["pool"] == len(savant_ids("batter", 2024)) and p["savant"]["need"] == 341
    assert {"Chase%", "Whiff%", "Sweet-Spot%", "Sprint"} <= set(p["savant"]["heads"])
    assert {r["col"]["key"]: r["rule"] for g in p["groups"] for r in g["rows"]}["wRC+"] == "q"
    html = page(client, f"/player/{JUDGE}")
    assert "ranked as Savant ranks them" in html and "2.1 plate appearances per team game" in html


# ---------- spans ----------

def test_span_rebuilds_ratios_from_totals(app):
    from web import db
    with app.app_context():
        one = db.table("bat", 2024, 2024, ("H", "AB", "AVG", "HR", "PA"))
        both = db.table("bat", 1955, 2024, ("H", "AB", "AVG", "HR", "PA", "wRC+"))
        i = next(i for i, r in enumerate(both.ident) if r["pid"] == JUDGE)
        j = next(j for j, r in enumerate(one.ident) if r["pid"] == JUDGE)
        assert both.cols["HR"][i] == one.cols["HR"][j] == 58      # only 2024 in the fixtures
        assert both.cols["AVG"][i] == pytest.approx(both.cols["H"][i] / both.cols["AB"][i])
        # A traded player's span row keeps one line, not one per club.
        assert sum(1 for r in both.ident if r["pid"] == CHISHOLM) == 1


def test_career_rows_match_their_seasons(con, app):
    from web import db
    with app.app_context():
        career = db.table("bat", 1955, 2024, ("HR", "PA"))   # whole history in the fixtures -> season 0
        i = next(i for i, r in enumerate(career.ident) if r["pid"] == SOTO)
        assert career.cols["HR"][i] == 41 and career.ident[i]["team"] == "NYY"


# ---------- pages ----------

ROUTES = ["/", "/standings", "/standings?season=1955", "/players", "/players?kind=pit",
          "/players?mode=statcast", "/players?kind=pit&mode=discipline", "/players?season=1955&to=2024",
          "/players?min=0&team=NYY", "/players?league=AL&pos=SS", "/players?kind=pit&pos=RP&min=20",
          "/teams", "/teams?kind=pit&mode=advanced", "/teams?season=1955&to=2024",
          f"/player/{JUDGE}", f"/player/{OHTANI}", f"/player/{SKUBAL}", f"/player/{CHISHOLM}",
          f"/player/{JUDGE}?bmode=statcast", "/team/NYY", "/team/BRO?season=1955", "/team/NYY?season=1955",
          f"/compare?p={JUDGE},{OHTANI}", "/compare", "/chart", "/about", "/healthz"]


@pytest.mark.parametrize("url", ROUTES)
def test_pages_render(client, url):
    html = page(client, url)
    assert "Traceback" not in html


def test_players_default_is_qualified(client, app):
    from web import queries
    html = page(client, "/players?season=2024")
    assert rows(html) == len(ids("batting", 2024))
    assert '<option value="q" selected>Qualified</option>' in html
    everyone = page(client, "/players?season=2024&min=0")
    assert rows(everyone) > 3 * rows(html)
    assert html.index('data-name="Aaron Judge"') < html.index('data-name="Juan Soto"')   # WAR order


def test_traded_player_shows_both_clubs(client):
    html = page(client, f"/player/{CHISHOLM}")
    assert "2+ teams" in html and 'class="stint child' in html
    assert html.count('/team/NYY?season=2024') >= 1 and html.count('/team/MIA?season=2024') >= 1
    roster = page(client, "/team/NYY?season=2024")
    assert 'data-name="Jazz Chisholm Jr."' in roster and "traded" in roster


def test_player_page_marks_qualified_seasons_and_leads(client):
    html = page(client, f"/player/{JUDGE}")
    assert '<span class="qmark"' in html
    row = html[html.index('data-v="2024"'):]
    row = row[:row.index("</tr>")]
    assert '<td data-v="58.0" class=" lead">58</td>' in row        # 58 HR led the majors
    assert '<td data-v="0.0" class=" lead">' not in row             # 0 CS is not a lead


def test_standings_groups(client):
    html = page(client, "/standings?season=2024")
    for title in ("AL East", "AL Central", "AL West", "NL East", "NL Central", "NL West"):
        assert f">{title}</h2>" in html
    old = page(client, "/standings?season=1955")
    assert ">American League</h2>" in old and ">National League</h2>" in old


def test_team_redirects_across_relocation(client):
    response = client.get("/team/LAD?season=1955")
    assert response.status_code == 302 and "/team/BRO?season=1955" in response.headers["Location"]


def test_search(client):
    found = client.get("/api/search?q=judge").get_json()
    assert found[0]["label"] == "Aaron Judge" and found[0]["url"] == f"/player/{JUDGE}"
    teams = client.get("/api/search?q=yankees").get_json()
    assert any(t["kind"] == "team" and t["code"] == "NYY" for t in teams)


def test_old_share_links_open_the_chart(client):
    response = client.get("/?view=player&player_type=Pitchers&p_x_stat=FIP&p_y_stat=ERA&season=2024&p_trend=true")
    assert response.status_code == 301
    location = response.headers["Location"]
    assert "/chart?" in location and "kind=pit" in location and "x=FIP" in location and "trend=1" in location


# ---------- chart api ----------

def test_chart_players_and_teams(client):
    data = client.get("/api/chart?view=player&kind=bat&x=wRC%2B&y=WAR&season=2024").get_json()
    assert data["count"] == len(ids("batting", 2024)) and data["axes"]["x"]["rule"] == "q"
    counts = client.get("/api/chart?view=player&kind=bat&x=HR&y=SB&season=2024").get_json()
    assert counts["count"] == data["count"] and counts["need"].startswith("Qualified")   # two counts: still qualified
    everyone = client.get("/api/chart?view=player&kind=bat&x=HR&y=SB&season=2024&min=1").get_json()
    assert everyone["count"] > 3 * counts["count"]
    war = client.get("/api/chart?view=player&kind=bat&x=bWAR&y=WAR&season=1955&to=2024&split=season").get_json()
    assert war["count"] == len(ids("batting", 1955)) + len(ids("batting", 2024))
    teams = client.get("/api/chart?view=team&x=pit:ERA&y=bat:wRC%2B&season=2024").get_json()
    assert teams["count"] == 30 and teams["axes"]["x"]["better"] is False


def test_chart_split_era_and_3d(client):
    split = client.get("/api/chart?view=player&x=OBP&y=SLG&season=1955&to=2024&split=season").get_json()
    seasons = {r[3] for r in split["rows"]}
    assert seasons == {1955, 2024}
    era = client.get("/api/chart?view=player&x=OBP&y=SLG&season=2024&era=1").get_json()
    xs = [r[5] for r in era["rows"]]
    assert 0 <= min(xs) and max(xs) <= 100 and era["axes"]["x"]["fmt"] == "pctl"
    cube = client.get("/api/chart?view=player&x=wRC%2B&y=WAR&z=SB&season=2024").get_json()
    assert cube["axes"]["z"]["key"] == "SB" and all(r[7] is not None for r in cube["rows"])


def test_chart_says_when_a_stat_has_no_data(client):
    data = client.get("/api/chart?view=player&x=Barrel%25&y=WAR&season=1955").get_json()
    assert "2024" in data["error"]


# ---------- formatting ----------

def test_formats():
    from web.fmt import fmt, ip_notation
    assert fmt(0.2634, "avg") == ".263" and fmt(1.043, "avg") == "1.043"
    assert fmt(0.243, "pct1") == "24.3%" and fmt(192.0, "d1", "IP") == "192.0"
    assert ip_notation(177 + 2 / 3) == "177.2" and fmt(None) == ""
    assert fmt(float("nan"), "d2") == ""


# ---------- follow-ups from the logo chat (2026-11-11) ----------

def test_historic_names_leagues_and_colors():
    from pipeline import teams as T
    assert T.team_name("CPI", 1890) == "Chicago Pirates" and T.league_name("CPI", 1890) == "Players' League"
    assert T.team_name("PIT", 1885) == "Pittsburg Alleghenys" and T.league("PIT", 1885) is None
    assert T.team_name("PIT", 1895) == "Pittsburgh Pirates" and T.league("PIT", 1895) == "NL"
    assert T.team_name("BSN", 1875) == "Boston Red Stockings" and T.league_name("BSN", 1875) == "National Association"
    assert T.team_name("CWH", 1915) == "Chicago Whales" and T.league_name("CWH", 1914) == "Federal League"
    assert T.league_name("HG", 1932) == "East-West League" and T.league_name("HG", 1940) == "Negro National League II"
    assert T.team_name("CLE", 1948) == "Cleveland Indians" and T.team_name("NYY", 2024) == "New York Yankees"
    assert T.color("TRO").lower() == "#1e7b3a" and T.color("NYY") == T.TEAM_COLORS["NYY"]


def test_negro_and_federal_league_logos():
    from pipeline import teams as T
    for code, season in (("HG", 1931), ("KCM", 1942), ("CWH", 1914), ("BEG", 1940), ("SLT", 1915)):
        path = T.logo(code, season)
        assert path and (T.LOGO_DIR / path).is_file(), (code, season, path)
    assert T.logo("HG", 1920) is None            # nothing before the dated logo
    sources = __import__("json").loads((T.LOGO_DIR / "eras" / "historic_sources.json").read_text())
    assert all(v["source_page"].startswith("https://") and v["license"] for v in sources.values())


def test_minimum_ladder_matches_fangraphs(client):
    from web import views
    assert len(views.LADDER) + 1 == 62 and views.LADDER[-1] == 10000
    html = page(client, "/players?kind=bat&season=2024&min=2750")
    assert 'value="2750" selected' in html and "Other number" in html
    assert "At least 2,750 PA." in html
    span = page(client, "/players?kind=bat&season=1955&to=2024&min=2750")
    assert "At least 2,750 PA over 1955&ndash;2024." in span
    html = page(client, "/players?kind=bat&season=2024")
    assert "Qualified: 502+ PA (3.1 per team game)." in html


def test_player_percentiles(app, client):
    from web import queries
    with app.app_context():
        p = queries.percentiles(JUDGE, "bat", 2024)
    assert p["qualified"] and p["pool"] > 100
    by = {r["col"]["key"]: r["pct"] for g in p["groups"] for r in g["rows"]}
    assert by["WAR"] >= 99 and by["wRC+"] >= 99 and 20 < by["K%"] < 50   # 24.3% K: below average, lower is better
    with app.app_context():
        s = queries.percentiles(SKUBAL, "pit", 2024)
    by = {r["col"]["key"]: r["pct"] for g in s["groups"] for r in g["rows"]}
    assert by["ERA"] >= 95 and by["K%"] >= 90
    html = page(client, f"/player/{JUDGE}")
    assert "Percentile ranks" in html and "qualified AL and NL hitters in 2024" in html


def test_percentile_card_opens_on_his_latest_full_workload():
    """Savant's percentile-rank bar (2.1 PA / 1.25 batters faced per team game), not 'qualified'."""
    from web.views import pct_default
    # Michael Soroka, 2026-12-05: qualified only in 2019 (174.2 IP); 116 IP and 473 batters faced in 2026.
    soroka = [{"season": 2018, "regular": False}, {"season": 2019, "regular": True},
              {"season": 2020, "regular": False}, {"season": 2023, "regular": False},
              {"season": 2024, "regular": True}, {"season": 2025, "regular": True}, {"season": 2026, "regular": True}]
    assert pct_default(soroka, 2026, None) == "2026"
    hurt = soroka[:-1] + [{"season": 2026, "regular": False}]        # 10 IP this year: last year's
    assert pct_default(hurt, 2026, None) == "2025"
    assert pct_default([{"season": 2026, "regular": False}], 2026, None) == "2026"    # a September call-up
    assert pct_default(soroka[:3], 2026, None) == "career"                          # retired
    assert pct_default(soroka, 2026, (2019, 2020)) == "span" and pct_default([], 2026, None) == ""


def test_player_rows_say_whether_he_met_savants_bar(app):
    from web import queries
    with app.app_context():
        skubal = (queries.player(SKUBAL, "pit", "standard") or {})["rows"][-1]
        clase = (queries.player(21032, "pit", "standard") or {})["rows"][-1]      # Emmanuel Clase: 74.1 IP, 270 faced
        tucker = (queries.player(TUCKER, "bat", "advanced") or {})["rows"][-1]    # 339 PA
    assert skubal["season"] == 2024 and skubal["regular"] and skubal["qualified"]
    assert clase["regular"] and not clase["qualified"]          # 270 >= 1.25 x 162 = 203; 74.1 < 162 IP
    assert not tucker["regular"] and not tucker["qualified"]    # 339 < 2.1 x 162 = 341 PA


def test_views_and_percentile_season_redraw_in_place(client):
    html = page(client, f"/player/{SKUBAL}")
    assert '<section class="section card" id="pct">' in html and 'data-nav="pseason" data-swap="pct"' in html
    assert '<div class="seg" data-swap="t-pit" data-param="pmode">' in html and 'data-value="advanced"' in html
    team = page(client, "/team/NYY?season=2024")
    assert '<section class="section" id="t-bat">' in team and 'data-swap="t-bat" data-param="bmode"' in team
    players = page(client, "/players")
    assert "data-swap" not in players                 # a leaderboard view still loads the page


def test_pre_1954_spans_keep_obp():
    """No sacrifice flies before 1954: Ruth's 1920-21 OBP is (H+BB+HBP)/(AB+BB+HBP)."""
    from pipeline import aggregate
    cols = {"AB": np.array([458.0, 540.0]), "PA": np.array([616.0, 693.0]), "H": np.array([172.0, 204.0]),
            "1B": np.array([73.0, 85.0]), "2B": np.array([36.0, 44.0]), "3B": np.array([9.0, 16.0]),
            "HR": np.array([54.0, 59.0]), "BB": np.array([150.0, 145.0]), "HBP": np.array([3.0, 4.0]),
            "SF": np.array([np.nan, np.nan]), "SO": np.array([80.0, 81.0]),
            "OBP": np.array([0.532, 0.512]), "SLG": np.array([0.847, 0.846]), "OPS": np.array([1.379, 1.358]),
            "BABIP": np.array([0.366, 0.373])}
    _keys, _first, out = aggregate.group_rows(np.array([1, 1]), cols, pitching=False)
    assert math.isclose(out["OBP"][0], (376 + 295 + 7) / (998 + 295 + 7), rel_tol=1e-9)
    assert not np.isnan(out["OPS"][0]) and not np.isnan(out["BABIP"][0])


# ---------- era-adjusted percentiles ----------

def _chart(client, **kw):
    from urllib.parse import urlencode
    data = client.get("/api/chart?" + urlencode(kw)).get_json()
    assert "error" not in data, data
    return [dict(zip(data["fields"], r)) for r in data["rows"]]


def test_era_percentile_matches_hand_calculation(client, app):
    from web import queries
    rows = _chart(client, view="player", kind="bat", x="OPS", y="WAR", season=2024, era=1)
    judge = next(r for r in rows if r["id"] == JUDGE)
    with app.app_context():
        lines, _ = queries.lines_for("bat", 2024, 2024, ("OPS",), min_mode="n", min_value=1)
    pool = np.sort([l["OPS"] for l in lines if l["qualified"]])
    mine = next(l["OPS"] for l in lines if l["pid"] == JUDGE)
    want = (np.searchsorted(pool, mine, "left") + np.searchsorted(pool, mine, "right")) / 2 / len(pool) * 100
    assert math.isclose(judge["x"], want, abs_tol=1e-3)


def test_era_filters_do_not_change_the_pool(client):
    base = {r["id"]: r["x"] for r in _chart(client, view="player", kind="bat", x="OPS", y="WAR", season=2024, era=1)}
    for f in ({"team": "NYY"}, {"pos": "OF"}, {"league": "AL"}):
        rows = _chart(client, view="player", kind="bat", x="OPS", y="WAR", season=2024, era=1, **f)
        assert rows and all(math.isclose(r["x"], base[r["id"]], abs_tol=1e-6) for r in rows if r["id"] in base), f


def test_era_span_is_weighted_mean_of_seasons(client):
    split = _chart(client, view="player", kind="bat", x="OPS", y="WAR", season=1955, to=2024, era=1, split="season", min=0)
    comb = _chart(client, view="player", kind="bat", x="OPS", y="WAR", season=1955, to=2024, era=1, min=0)
    for pid in {r["id"] for r in comb}:
        seasons = [r for r in split if r["id"] == pid and r["x"] is not None]
        if not seasons:
            continue
        want = sum(r["x"] * r["w"] for r in seasons) / sum(r["w"] for r in seasons)
        got = next(r["x"] for r in comb if r["id"] == pid)
        assert math.isclose(got, want, abs_tol=0.01), pid


def test_league_groups():
    from pipeline import teams as T
    assert T.league_group("NYY", 1932) == T.league_group("BRO", 1932) == "MLB"
    assert T.league_group("HG", 1932) == "East-West League"
    assert T.league_group("CWH", 1915) == "Federal League"
    assert T.league_group("CPI", 1890) == "Players' League" and T.league_group("BSN", 1890) == "MLB"


# ---------- fWAR and bWAR ----------

def test_bwar_matches_baseball_reference(app, con):
    from web import db
    with app.app_context():
        t = db.table("bat", 2024, 2024, ("WAR", "bWAR"))
        idx = {r["pid"]: i for i, r in enumerate(t.ident)}
        assert math.isclose(t.cols["bWAR"][idx[JUDGE]], 10.90, abs_tol=0.005)
        assert math.isclose(t.cols["bWAR"][idx[CHISHOLM]], 1.40 + 1.52, abs_tol=0.005)   # two stints summed
        assert abs(t.cols["WAR"][idx[JUDGE]] - t.cols["bWAR"][idx[JUDGE]]) > 0.05          # two different stats
        p = db.table("pit", 2024, 2024, ("bWAR",))
        assert math.isclose(p.cols["bWAR"][[r["pid"] for r in p.ident].index(SKUBAL)], 6.66, abs_tol=0.005)
        s = db.table("sbat", 2024, 2024, ("bWAR",))
        stints = {r["team"]: s.cols["bWAR"][i] for i, r in enumerate(s.ident) if r["pid"] == CHISHOLM}
        assert math.isclose(stints["MIA"], 1.40, abs_tol=0.005) and math.isclose(stints["NYY"], 1.52, abs_tol=0.005)
    share = con.execute("SELECT COUNT(*) FROM players WHERE bwar IS NOT NULL").fetchone()[0] / \
        con.execute("SELECT COUNT(*) FROM players").fetchone()[0]
    assert share > 0.95


def test_war_is_labelled_fwar(client):
    html = page(client, "/players?kind=bat&season=2024")
    assert ">fWAR<" in html and ">bWAR<" in html
    player = page(client, f"/player/{JUDGE}")
    assert "career fWAR" in player and "10.9</b> bWAR" in player
    assert "fWAR and bWAR" in page(client, "/about")
    data = client.get("/api/chart?view=player&kind=bat&x=bWAR&y=WAR&season=2024").get_json()
    assert data["axes"]["y"]["label"] == "fWAR" and data["axes"]["x"]["label"] == "bWAR"


# ---------- player page: spans, career percentiles, summary ----------

def test_player_span_row_and_percentiles(client, app):
    from web import queries
    html = page(client, f"/player/{JUDGE}?from=1955&to=2024&bmode=advanced")
    assert 'class="total spanrow fixed"' in html and ">Clear</a>" in html
    assert 'button type="button" class="yr" data-season="2024"' in html
    assert '<option value="span" selected>' in html               # the span drives the percentile panel
    with app.app_context():
        span = queries.player_span(JUDGE, "bat", "standard", 2024, 2024)
        season = queries.percentiles(JUDGE, "bat", 2024)
        same = queries.percentiles(JUDGE, "bat", 2024, 2024)
        both = queries.percentiles(JUDGE, "bat", 1955, 2024)   # the fixtures hold 1955 and 2024 only
    assert span["values"]["HR"] == 58 and span["qualified"]
    assert season == same
    assert both["season"] is None and (both["lo"], both["hi"]) == (1955, 2024)
    assert both["need"] == 1000 or both["need"] < 1000          # FanGraphs' multi-season cut
    html = page(client, f"/player/{JUDGE}?pseason=career")
    assert '<option value="career" selected>Career</option>' in html and "qualified line over the same seasons" in html


def test_player_summary_counts_games_in_every_mode(client):
    html = page(client, f"/player/{JUDGE}?bmode=advanced")
    assert "PA · 0 G" not in html and re.search(r"PA · \d{2,3} G", html)


def test_team_chart_defaults_to_adjusted_pitching(client):
    from web import charts
    assert charts.DEFAULTS["team"] == ("pit:ERA+", "bat:wRC+")       # both park and league adjusted, 100 = average
    data = client.get("/api/chart?view=team&x=pit:ERA%2B&y=bat:wRC%2B&season=2024").get_json()
    assert data["axes"]["x"]["better"] is True


def test_era_plus_from_baseball_reference(app, con):
    """ERA+ = 100 * ER_lg / ER from Baseball-Reference's WAR file; teams add up
    their pitchers' parts. Skubal 2024 is 174 on his Baseball-Reference page."""
    from web import db
    with app.app_context():
        p = db.table("pit", 2024, 2024, ("ERA+", "ERA"))
        i = [r["pid"] for r in p.ident].index(SKUBAL)
        assert math.isclose(p.cols["ERA+"][i], 173.52, abs_tol=0.01)
        career = db.table("pit", 1871, 2026, ("ERA+",))
        j = [r["pid"] for r in career.ident].index(SKUBAL)
        assert math.isclose(career.cols["ERA+"][j], 173.52, abs_tol=0.01)    # one season in the fixtures
        t = db.table("tpit", 2024, 2024, ("ERA+", "ERA-"))
        by = {r["team"]: k for k, r in enumerate(t.ident)}
        assert math.isclose(t.cols["ERA+"][by["DET"]], 114.9, abs_tol=0.1)
        both = [(t.cols["ERA+"][k], t.cols["ERA-"][k]) for k in range(len(t.ident)) if not np.isnan(t.cols["ERA+"][k])]
        assert len(both) == 30
        assert all(abs(plus - 10000 / minus) < 12 for plus, minus in both)    # close to FanGraphs, different park factors
    assert con.execute("SELECT name, lower FROM catalog WHERE kind='pit' AND stat='ERA+'").fetchone()[1] == 0
    assert con.execute("SELECT COUNT(*) FROM catalog WHERE stat IN ('ERlg', 'bER')").fetchone()[0] == 0


def _br_ops_plus(name, year):
    """Baseball-Reference's own OPS+ for a one-club season, from the fixture file."""
    import csv
    with gzip.open(FIXTURES / "bwar" / "war_daily_bat.txt.gz", "rt", encoding="utf-8", newline="") as handle:
        hits = [r for r in csv.DictReader(handle) if r["name_common"] == name and r["year_ID"] == str(year)]
    assert len(hits) == 1
    return float(hits[0]["OPS_plus"])


def test_ops_plus_from_baseball_reference(app, con):
    """OPS+ = 100 * (TOB / TOB_lg + TB / TB_lg - 1): Baseball-Reference's league side,
    FanGraphs' counts. Equals Baseball-Reference's published OPS+; spans and teams add
    up the parts; the league line is 100."""
    from web import db, queries
    with app.app_context():
        t = db.table("bat", 2024, 2024, ("OPS+", "OPS", "wRC+"))
        pids = [r["pid"] for r in t.ident]
        for pid, name in ((JUDGE, "Aaron Judge"), (SOTO, "Juan Soto"), (OHTANI, "Shohei Ohtani")):
            assert math.isclose(t.cols["OPS+"][pids.index(pid)], _br_ops_plus(name, 2024), abs_tol=0.05), name
        span = db.table("bat", 1955, 2024, ("OPS+",))
        j = [r["pid"] for r in span.ident].index(JUDGE)
        assert math.isclose(span.cols["OPS+"][j], t.cols["OPS+"][pids.index(JUDGE)], abs_tol=0.01)   # parts add up
        career = db.table("bat", 1871, 2026, ("OPS+",))
        k = [r["pid"] for r in career.ident].index(JUDGE)
        assert math.isclose(career.cols["OPS+"][k], t.cols["OPS+"][pids.index(JUDGE)], abs_tol=0.01)
        teams_ = db.table("tbat", 2024, 2024, ("OPS+", "wRC+"))
        both = [(teams_.cols["OPS+"][i], teams_.cols["wRC+"][i]) for i in range(len(teams_.ident))
                if not np.isnan(teams_.cols["OPS+"][i])]
        assert len(both) == 30 and all(abs(o - w) < 12 for o, w in both)
        assert queries.league_season("bat", 2024, "MLB", ("OPS+",))["OPS+"] == 100
    row = con.execute("SELECT lower, fmt, grp FROM catalog WHERE kind='bat' AND stat='OPS+'").fetchone()
    assert tuple(row) == (0, "d0", "standard")
    assert con.execute("SELECT COUNT(*) FROM catalog WHERE stat IN ('TOBlg', 'TBlg', 'bTOB', 'bTB')").fetchone()[0] == 0


def test_traded_hitter_lines_pair_with_the_same_club(app):
    """A traded player's per-club lines take Baseball-Reference's stint for that club.
    Chisholm 2024 on Baseball-Reference: MIA 1.40 bWAR, OPS+ 101; NYY 1.52, OPS+ 131."""
    from web import db
    with app.app_context():
        t = db.table("sbat", 2024, 2024, ("bWAR", "OPS+", "PA"))
        lines = {r["team"]: i for i, r in enumerate(t.ident) if r["pid"] == CHISHOLM}
        assert set(lines) == {"MIA", "NYY"}
        assert math.isclose(t.cols["bWAR"][lines["MIA"]], 1.40, abs_tol=0.005)
        assert math.isclose(t.cols["bWAR"][lines["NYY"]], 1.52, abs_tol=0.005)
        assert math.isclose(t.cols["OPS+"][lines["MIA"]], 101.50, abs_tol=0.05)
        assert math.isclose(t.cols["OPS+"][lines["NYY"]], 130.85, abs_tol=0.05)


def test_per_club_file_never_teaches_club_codes():
    """Club codes come from the season file. Learned from the per-club file, where
    every player had several clubs, the only votes were odd lines (a FanGraphs NYY
    line whose one Baseball-Reference stint is KCR) and they swapped real stints:
    2022 Benintendi showed his KCR 2.30 bWAR under the Yankees and 0.55 under KC."""
    from pipeline import bwar
    b = bwar.BWar(None)
    b.loaded = True
    row = lambda name, pid, mlb, team, stint, pa, war: {
        "name_common": name, "player_ID": pid, "mlb_ID": mlb, "year_ID": "2022", "team_ID": team,
        "stint_ID": stint, "PA": pa, "WAR": war, "TOB_lg": "1.0", "TB_lg": "1.0"}
    b._load("bat", [row("Andrew Benintendi", "beninan01", "643217", "KCR", "1", "390", "2.30"),
                    row("Andrew Benintendi", "beninan01", "643217", "NYY", "2", "131", "0.55"),
                    row("Odd One", "oddon01", "1", "KCR", "1", "4", "0.0"),
                    row("Odd Two", "oddtw01", "2", "ARI", "1", "3", "0.0")])
    ident = [{"pid": 1, "mlbam": 643217, "name": "Andrew Benintendi", "team": "KCR"},
             {"pid": 1, "mlbam": 643217, "name": "Andrew Benintendi", "team": "NYY"},
             {"pid": 2, "mlbam": 1, "name": "Odd One", "team": "NYY"},
             {"pid": 2, "mlbam": 1, "name": "Odd One", "team": "TEX"},
             {"pid": 3, "mlbam": 2, "name": "Odd Two", "team": "KCR"},
             {"pid": 3, "mlbam": 2, "name": "Odd Two", "team": "SEA"}]
    assert b.clubs("bat", 2022, ident) == {"NYY": "KCR", "TEX": "KCR", "KCR": "ARI", "SEA": "ARI"}   # the old votes
    war = b.stint_columns("sbat", 2022, ident, np.array([390, 131, 2, 2, 2, 1], dtype=np.float64))["bWAR"]
    assert math.isclose(war[0], 2.30, abs_tol=1e-6) and math.isclose(war[1], 0.55, abs_tol=1e-6)


def test_bwar_hitter_rows_carry_ops_plus_parts_and_rows_without_war_stay_out():
    """OPS+'s league side rides on the bWAR stints; a row with no WAR stays out even
    if he batted, so namesakes never enter the name matching (bWAR unchanged)."""
    from pipeline import bwar
    b = bwar.BWar(None)
    b.loaded = True
    base = {"year_ID": "2024", "team_ID": "ABC", "PA": "3", "WAR": "NULL", "TOB_lg": "1.000", "TB_lg": "1.100"}
    b._load("bat", [{**base, "name_common": "No War", "player_ID": "now01", "mlb_ID": "1"},
                    {**base, "name_common": "Some War", "player_ID": "som01", "mlb_ID": "2", "WAR": "0.2"}])
    assert b._find("bat", 2024, 1, None, None) is None
    hit = b._find("bat", 2024, 2, None, None)
    assert hit and abs(hit[0][2] - 0.2) < 1e-9 and abs(hit[0][3] - 1.0) < 1e-9 and abs(hit[0][4] - 1.1) < 1e-9


def test_bwar_names_with_accents_are_repaired():
    from pipeline import bwar
    assert bwar.fix_text("David G\u00c3\u00b3mez") == "David G\u00f3mez"
    assert bwar.fix_text("Ra\u00c3\u00bal \u00c3\u0081lvarez") == "Ra\u00fal \u00c1lvarez"
    assert bwar.fix_text("Jos\u00e9 Abreu") == "Jos\u00e9 Abreu"           # already right: unchanged
    assert bwar.norm(bwar.fix_text("Juan Padr\u00c3\u00b3n")) == bwar.norm("Juan Padr\u00f3n")


def test_bwar_surname_fallback_stays_within_the_club():
    from pipeline import bwar
    b = bwar.BWar(None)
    b.loaded = True
    rows = [{"name_common": "Latimer", "year_ID": "1921", "team_ID": "ABC", "player_ID": "lat01", "mlb_ID": "818555",
             "IPouts": "173", "WAR": "0.4", "ER_lg": "30.0", "ERA_plus": "120"},
            {"name_common": "John Smith", "year_ID": "1921", "team_ID": "ABC", "player_ID": "smi01", "mlb_ID": "1",
             "IPouts": "30", "WAR": "0.1", "ER_lg": "5.0", "ERA_plus": "100"},
            {"name_common": "Joe Smith", "year_ID": "1921", "team_ID": "ABC", "player_ID": "smi02", "mlb_ID": "2",
             "IPouts": "30", "WAR": "0.1", "ER_lg": "5.0", "ERA_plus": "100"}]
    b._load("pit", rows)
    hit = b._find("pit", 1921, None, "(Unknown) Latimer", "ABC", 57.0)
    assert hit and abs(hit[0][2] - 0.4) < 1e-9 and abs(hit[0][4] - 25.0) < 1e-9     # bER = 100 * 30 / 120
    assert b._find("pit", 1921, None, "(Unknown) Latimer", "COB", 57.0) is None      # another club: no match
    assert b._find("pit", 1921, None, "(Unknown) Latimer", "ABC", 5.0) is None       # 5 IP vs 57.2: a namesake
    assert b._find("pit", 1921, None, "(Unknown) Latimer", "ABC") is None            # no innings to check
    assert b._find("pit", 1921, None, "(Unknown) Smith", "ABC", 10.0) is None        # two Smiths: ambiguous


# ---------- Baseball Savant and league averages ----------

def test_savant_stats_match_savant(app):
    """Judge 2024 on baseballsavant.com: Chase% 22.0... values come straight from
    Savant's CSV; spans are rebuilt from counts, so one season equals itself."""
    from web import db
    with app.app_context():
        t = db.table("bat", 2024, 2024, ("Chase%", "Whiff%", "Sweet-Spot%", "xwOBAcon", "svZone%", "Sprint", "Barrel/PA"))
        i = [r["pid"] for r in t.ident].index(JUDGE)
        assert t.cols["Chase%"][i] > 0 and abs(t.cols["Chase%"][i] - 0.2) < 0.06
        assert 0.25 < t.cols["Whiff%"][i] < 0.40 and t.cols["xwOBAcon"][i] > 0.5 and 26 < t.cols["Sprint"][i] < 29
        span = db.table("bat", 1955, 2024, ("Chase%", "Whiff%", "xwOBAcon"))
        j = [r["pid"] for r in span.ident].index(JUDGE)
        for stat in ("Chase%", "Whiff%", "xwOBAcon"):
            assert abs(span.cols[stat][j] - t.cols[stat][i]) < 1e-4      # rebuilt from counts: same season, same value
        p = db.table("pit", 2024, 2024, ("xwOBA", "Whiff%", "Chase%"))
        k = [r["pid"] for r in p.ident].index(SKUBAL)
        assert 0.2 < p.cols["xwOBA"][k] < 0.3 and p.cols["Whiff%"][k] > 0.25


def test_league_rows(app, con):
    from web import queries
    with app.app_context():
        lg = queries.league_season("bat", 2024, "MLB", ("AVG", "K%", "wRC+", "HR", "Chase%", "Whiff%", "EV"))
        assert lg["wRC+"] == 100 and "HR" not in lg                         # index stats are 100; counts are not shown
        assert 0.23 < lg["AVG"] < 0.26 and 0.20 < lg["K%"] < 0.25
        assert 0.26 < lg["Chase%"] < 0.31 and 0.23 < lg["Whiff%"] < 0.28 and 87 < lg["EV"] < 90
        al = queries.league_season("bat", 2024, "AL", ("AVG",))
        assert al and abs(al["AVG"] - lg["AVG"]) < 0.01
        assert queries.league_season("bat", 1955, "MLB", ("AVG",))["AVG"] > 0.24
        pit = queries.league_season("pit", 2024, "MLB", ("ERA", "ERA+", "xwOBA"))
        assert 3.5 < pit["ERA"] < 4.5 and pit["ERA+"] == 100 and 0.29 < pit["xwOBA"] < 0.34
        both = queries.league_over("bat", ((1955, "MLB"), (2024, "MLB")), ("AVG", "K%", "wRC+"))
        assert both["wRC+"] == 100
        assert lg["K%"] > both["K%"] > queries.league_season("bat", 1955, "MLB", ("K%",))["K%"]
        assert queries.league_label("Negro National League II") == "NN2" and queries.league_label("Negro Leagues") != "NL"
    hidden = [r[0] for r in con.execute("SELECT stat FROM catalog WHERE stat GLOB 'sv[A-Z]*'")]
    assert hidden and all(stat.endswith("%") for stat in hidden)            # the counts are never offered


def test_league_rows_on_pages(client):
    html = page(client, f"/player/{JUDGE}?bmode=savant")          # one season in the fixtures: one MLB row
    assert html.count('class="lgrow fixed"') == 1 and 'lgrow child every' not in html
    assert ">Chase%<" in html and ">Whiff%<" in html and ">28.5%<" in html      # 2024 MLB chase rate
    board = page(client, "/players?kind=bat&season=2024&mode=statcast")
    assert 'class="lgrow fixed"' in board and "MLB average" in board
    teams = page(client, "/teams?kind=pit&season=2024")
    assert "MLB average" in teams


def test_savant_percentiles_only_in_statcast_era(app):
    from web import queries
    with app.app_context():
        now = queries.percentiles(JUDGE, "bat", 2024)
        keys = {r["col"]["key"] for g in now["groups"] for r in g["rows"]}
        assert "Chase%" in keys and "O-Swing%" not in keys
        assert queries._pct_pick(("Chase%", "O-Swing%"), 2014) == "O-Swing%"


def test_team_tables_have_no_savant_columns(client):
    html = page(client, "/teams?kind=bat&season=2024&mode=statcast")
    assert "mode=savant" not in html and "xwOBAcon" not in html and ">Barrel%<" in html
    assert "Chase%" not in page(client, "/teams?kind=bat&season=2024&mode=savant")      # falls back to standard


def test_chart_stat_pickers_are_searchable(client):
    html = page(client, "/chart")
    assert "statpick.js" in html and html.index("statpick.js") < html.index("chart.js")
    assert '<select id="c-x" data-statpick>' in html and '<select id="c-z" data-statpick data-clear>' in html
    assert client.get("/static/statpick.js").status_code == 200


# ---------- stats that start mid-career (plate discipline 2002, Statcast 2015) ----------

def test_partial_coverage_labels_and_ranks(app):
    from web import queries
    with app.app_context():
        assert queries.years(2002, 2004) == "2002\u201304" and queries.years(1998, 2004) == "1998\u20132004"
        assert queries.stat_first("bat", "EV") == 2024 and queries.stat_first("bat", "AVG") == 1955   # fixtures
        assert queries.partial("bat", ("EV", "AVG", "K%"), 1955, 2024) == {"EV": 2024}
        assert queries.partial("bat", ("EV",), 2024, 2024) == {}
        # Over 1955-2024 his EV covers 2024 only and ranks against everyone's 2024 EV.
        span = queries.percentiles(JUDGE, "bat", 1955, 2024)
        one = queries.percentiles(JUDGE, "bat", 2024)
        ev = {r["col"]["key"]: r for g in span["groups"] for r in g["rows"]}["EV"]
        ev1 = {r["col"]["key"]: r for g in one["groups"] for r in g["rows"]}["EV"]
        assert ev["cover"] == "2024" and ev["pct"] == ev1["pct"]
        assert span["cover_notes"] and span["cover_notes"][0]["first"] == 2024 and "EV" in span["cover_notes"][0]["heads"]
        later = queries.partial("bat", [r["col"]["key"] for g in span["groups"] for r in g["rows"]], 1955, 2024)
        assert all(("cover" in r) == (r["col"]["key"] in later) for g in span["groups"] for r in g["rows"])
        # The league line over 1955 and 2024 keeps EV (2024's) instead of dropping it.
        lg = queries.league_over("bat", ((1955, "MLB"), (2024, "MLB")), ("EV", "AVG"))
        assert lg["EV"] == queries.league_season("bat", 2024, "MLB", ("EV",))["EV"] and lg["AVG"]


def test_team_bwar_adds_up_its_players(app, client):
    """Team bWAR = its players' bWAR (traded players by club), as Baseball-Reference
    totals it; 2024 Dodgers hitting 38.2 and Braves pitching 26.1 on BR."""
    from web import db
    with app.app_context():
        for kind in ("bat", "pit"):
            t = db.table("t" + kind, 2024, 2024, ("bWAR",))
            by = {r["team"]: float(t.cols["bWAR"][k]) for k, r in enumerate(t.ident)}
            assert len(by) == 30 and not any(np.isnan(v) for v in by.values())
            p = db.table(kind, 2024, 2024, ("bWAR",))
            assert math.isclose(sum(by.values()), float(np.nansum(p.cols["bWAR"])), abs_tol=0.5)
        hit = db.table("tbat", 2024, 2024, ("bWAR",))
        lad = [float(hit.cols["bWAR"][k]) for k, r in enumerate(hit.ident) if r["team"] == "LAD"][0]
        assert math.isclose(lad, 38.2, abs_tol=0.15)
    html = page(client, "/teams?kind=bat&season=2024")
    assert ">bWAR<" in html


def test_bwar_id_stem_and_club_codes():
    from pipeline import bwar
    assert bwar.stem("George Pearce") == "pearcge"        # BR pearcge01, listed as "George Pierce"
    assert bwar.stem("Ken Griffey Jr.") == "griffke" and bwar.stem("(Unknown) Latimer") == ""
    b = bwar.BWar(None)
    b.stints["pit"] = {("id", "1", 1899): {"x01": [("CHC", 300.0, 2.0, 100.0, 90.0)]}}
    clubs = b.clubs("pit", 1899, [{"team": "CHI", "mlbam": 1}, {"team": "- - -", "mlbam": 1}])
    assert clubs == {"CHI": "CHC"}


def test_league_filter_counts_only_play_in_that_league(app, client):
    """AL or NL shows only play in that league: a player traded across leagues
    counts his stints there; one traded within a league keeps his season line."""
    from web import db, queries
    from pipeline import teams as T
    assert T.in_league("MIL", 1997, "AL") and T.in_league("MIL", 1998, "NL")
    assert T.in_league("HOU", 2012, "NL") and T.in_league("HOU", 2013, "AL")
    assert not T.in_league("KCM", 1943, "NL") and not T.in_league("KCM", 1943, "AL")
    with app.app_context():
        def line(lg, name):
            lines, _ = queries.lines_for("bat", 2024, 2024, ("PA", "AVG"), min_mode="n", min_value=1, league=lg)
            return next((l for l in lines if l["name"] == name), None)
        whole = line("", "Isaac Paredes")           # TBR then CHC: 641 PA
        al, nl = line("AL", "Isaac Paredes"), line("NL", "Isaac Paredes")
        assert whole["team"] == T.MULTI_TEAM and whole["PA"] == 641
        assert (al["team"], al["PA"]) == ("TBR", 429) and (nl["team"], nl["PA"]) == ("CHC", 212)
        assert line("NL", "Randy Arozarena") is None  # TBR then SEA: AL only
        aro = line("AL", "Randy Arozarena")
        assert aro["team"] == T.MULTI_TEAM and aro["PA"] == line("", "Randy Arozarena")["PA"]
        # Over a span the league-only table still adds up every NL club's batters.
        nl_t = db.table("bat", 1955, 2024, ("PA",), "NL")
        nl_teams = db.table("tbat", 1955, 2024, ("PA",), "NL")
        assert math.isclose(float(np.nansum(nl_t.cols["PA"])), float(np.nansum(nl_teams.cols["PA"])), rel_tol=0.002)
    assert "NL play only" in page(client, "/players?league=NL")
    assert "NL seasons only" in page(client, "/teams?league=NL&season=1955&to=2024")


def test_team_games_and_the_average_clubs_wrc(app, client):
    """A club's G is its games (TG), not its players' games added up; beside team
    lines the league row's wRC+ is the average club's (pitchers' hitting included)."""
    from web import db, queries
    with app.app_context():
        t = db.table("tbat", 2024, 2024, ("G",))
        games = {r["team"]: t.cols["G"][i] for i, r in enumerate(t.ident)}
        assert games["NYY"] == 162 and max(games.values()) <= 163
        span = db.table("tbat", 1955, 2024, ("G",), "NL")
        rec = queries._records(1955, 2024, "NL")
        for i, r in enumerate(span.ident):
            wl = rec.get(r["teamid"]) or {}
            assert 0 <= span.cols["G"][i] - (wl.get("w", 0) + wl.get("l", 0)) <= 25, r["team"]   # ties only
        for lg, lo, hi, low, high in (("NL", 1955, 1955, 88, 97), ("NL", 2024, 2024, 98, 102), ("AL", 2024, 2024, 98, 102)):
            avg = queries.team_index_average("bat", lo, hi, ("wRC+",), lg)["wRC+"]
            tt = db.table("tbat", lo, hi, ("wRC+", "PA"), lg)
            mean = float(np.nansum(tt.cols["wRC+"] * tt.cols["PA"]) / np.nansum(tt.cols["PA"]))
            assert math.isclose(avg, mean) and low <= avg <= high, (lg, lo, avg)
        assert queries.team_league_row("bat", 1955, 1955, ("wRC+", "AVG"), "NL")["wRC+"] < 97
        assert queries.league_range("bat", 1955, 1955, ("wRC+",), "NL")["wRC+"] == 100   # players: still 100
    html = page(client, "/teams?league=NL&season=1955&kind=bat")
    assert "the average row is the average club" in html


# ---------------------------------------------------------------- home-screen app


def test_installable_and_ready_for_offline(client):
    import json
    html = client.get("/").get_data(as_text=True)
    assert '<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">' in html
    assert 'rel="apple-touch-icon"' in html
    manifest = client.get("/manifest.webmanifest")
    assert manifest.mimetype == "application/manifest+json"
    body = json.loads(manifest.get_data(as_text=True))
    assert (body["id"], body["start_url"], body["scope"], body["display"]) == ("/", "/", "/", "standalone")
    assert {icon["purpose"] for icon in body["icons"]} == {"any", "maskable"}
    for icon in body["icons"] + [s["icons"][0] for s in body["shortcuts"]]:
        assert client.get(icon["src"]).status_code == 200, icon["src"]
    for shortcut in body["shortcuts"]:
        assert client.get(shortcut["url"]).status_code == 200, shortcut["url"]
    worker = client.get("/sw.js")
    assert worker.mimetype == "application/javascript"
    assert worker.headers["Cache-Control"] == "no-cache"
    first, rest = worker.get_data(as_text=True).split("\n", 1)
    assert first.startswith("const CONFIG = ") and first.endswith(";")
    config = json.loads(first[len("const CONFIG = "):-1])
    assert config["pages"][0] == "/" and "/team/NYY" in config["pages"]
    assert config["css"] in config["static"] and all("?v=" in url for url in config["static"])
    assert "self.addEventListener(\"fetch\"" in rest
    for url in config["static"] + config["pages"]:
        assert client.get(url).status_code == 200, url


def test_team_chart_find_lights_up_a_players_clubs(client):
    """Teams view, a player's name: his clubs, by season and by franchise."""
    found = client.get("/api/chart/find?q=judge&season=2024").get_json()["players"]
    judge = next(p for p in found if p["pid"] == JUDGE)
    assert [s[:2] for s in judge["stints"]] == [[2024, "NYY"]] and isinstance(judge["stints"][0][2], int)
    teams = client.get("/api/chart?view=team&x=bat:wRC%2B&y=pit:ERA%2B&season=2024").get_json()
    nyy = next(r for r in teams["rows"] if r[2] == "NYY")
    assert nyy[0] == "NYY" and nyy[3] == 2024        # single season: matched by season and code
    assert client.get("/api/chart/find?q=ju&season=2024").get_json()["players"] == []   # too short
    assert 'id="c-find-note"' in client.get("/chart").get_data(as_text=True)


def test_player_chart_rows_say_which_clubs_each_player_played_for(client, app, con):
    """The Team menu highlights on the chart: each row carries franchise ids (every club, by stints),
    and the menu lists the clubs with theirs. The API no longer needs a team to filter by."""
    html = page(client, "/chart")
    nyy = con.execute("SELECT teamid FROM team_seasons WHERE season=2024 AND team='NYY'").fetchone()[0]
    assert f'<option value="NYY" data-fid="{nyy}">' in html and 'id="c-only"' in html
    data = client.get("/api/chart?view=player&kind=bat&x=wRC%2B&y=WAR&season=2024&min=1").get_json()
    field = data["fields"].index("fids")
    by_id = {r[0]: r for r in data["rows"]}
    assert by_id[JUDGE][field] == [nyy]
    # a traded player's season line says only "- - -"; his clubs are his stints
    traded = con.execute("SELECT pid FROM rows WHERE kind='bat' AND season=2024 AND team='- - -'").fetchall()
    many = [by_id[t[0]][field] for t in traded if t[0] in by_id]
    assert many and all(len(f) >= 2 for f in many)
    # the same players whatever team the old filter named: the whole league stays
    assert len(client.get("/api/chart?view=player&kind=bat&x=wRC%2B&y=WAR&season=2024&min=1&team=NYY").get_json()["rows"]) < len(data["rows"])
    # pitchers read the pitching rows and stints
    pit = client.get("/api/chart?view=player&kind=pit&x=FIP&y=ERA&season=2024&min=1").get_json()
    assert all(r[pit["fields"].index("fids")] for r in pit["rows"])
    # a span counts the club by franchise: the 1955 Brooklyn Dodgers are the Dodgers of 2024
    lad = con.execute("SELECT teamid FROM team_seasons WHERE season=2024 AND team='LAD'").fetchone()[0]
    snider = con.execute("SELECT pid FROM rows WHERE kind='bat' AND season=1955 AND team='BRO' LIMIT 1").fetchone()[0]
    from web import queries
    with app.app_context():
        assert lad in queries.club_fids("bat", 1955, 2024)[snider]
        assert queries.club_fids("bat", 1955, 1955)[snider] == [lad]     # BRO then, the same franchise as LAD
        assert queries.club_fids("bat", 2024, 2024).get(snider) is None     # no 2024 season: no clubs


def test_stat_ranges_on_players(client, app):
    """?f=stat:lo:hi keeps players whose value, as the table shows it, is inside the range."""
    from web import queries, ranges
    with app.app_context():
        everyone, cols, _, _ = queries.player_table("bat", 2024, 2024, "standard", "n", 0, "", "", "", "")
        quals = queries.player_table("bat", 2024, 2024, "advanced", "q", 0, "", "", "", "")[0]   # Advanced shows K%
        quals_hr = {l["pid"]: l for l in queries.player_table("bat", 2024, 2024, "standard", "q", 0, "", "", "", "")[0]}
        pitchers = queries.player_table("pit", 2024, 2024, "standard", "n", 0, "", "", "", "")[0]
    hr = [l for l in everyone if (l.get("HR") or 0) >= 30]
    html = page(client, "/players?season=2024&min=0&f=HR:30:")
    assert rows(html) == len(hr) > 0 and "HR \u2265 30" in html and "+ Stat range" in html
    # K% is typed as the table shows it (24.3, not .243); a stat the view lacks becomes a column.
    k = [l for l in quals if l.get("K%") is not None and round(l["K%"] * 100, 1) <= 15]
    html = page(client, "/players?season=2024&f=K%25::15")
    assert rows(html) == len(k) > 0 and '<th data-key="K%"' in html and "K% \u2264 15" in html
    # Two ranges at once, and a range with both ends.
    both = [l for l in quals_hr.values() if (l.get("HR") or 0) >= 20 and l.get("AVG") is not None and .270 <= round(l["AVG"], 3) <= .300]
    html = page(client, "/players?season=2024&f=HR:20:,AVG:.27:.3")
    assert rows(html) == len(both) and "AVG .270\u2013.300" in html and "Clear all" in html
    # Innings as box scores write them: 150.1 is 150 1/3.
    ip = [l for l in pitchers if l.get("IP") is not None and round(l["IP"] * 3) >= 451]
    assert rows(page(client, "/players?kind=pit&season=2024&min=0&f=IP:150.1:")) == len(ip) > 0
    assert ranges.innings(150.1) == 150 + 1 / 3 and ranges.innings(150.2) == 150 + 2 / 3
    # Bad parts are ignored; switching Batting/Pitching drops the ranges (the stats differ).
    assert f"of {len(everyone):,} players" in page(client, "/players?season=2024&min=0&f=nope:1:2,HR:x:")
    html = page(client, "/players?season=2024&f=HR:30:")
    assert 'href="/players?season=2024&amp;per=1000&amp;kind=pit"' in html
    assert "Widen or remove a stat range." in page(client, "/players?season=2024&f=HR:500:")


def test_stat_ranges_on_teams(client, app):
    from web import queries, ranges
    with app.app_context():
        clubs = queries.team_table("bat", 2024, 2024, "standard", "", "")[0]
        iso = {t["team"]: t.get("ISO") for t in queries.team_table("bat", 2024, 2024, "advanced", "", "")[0]}
        offered = ranges.columns_for("bat", team=True)
        assert "pct" in offered and "HR" in offered and not {"xwOBAcon", "Chase%", "Whiff%"} & set(offered)
    winners = [t for t in clubs if t["pct"] is not None and round(t["pct"], 3) >= .55]
    html = page(client, "/teams?season=2024&f=pct:.55:")
    assert rows(html) == len(winners) > 0 and "PCT \u2265 .550" in html
    assert html.count('data-key="pct"') == 1          # the record column is not added twice
    power = [t for t in clubs if (t.get("HR") or 0) >= 200 and iso.get(t["team"]) is not None
             and round(iso[t["team"]], 3) >= .17]
    html = page(client, "/teams?season=2024&f=HR:200:,ISO:.17:")
    assert rows(html) == len(power) and '<th data-key="ISO"' in html
    assert "No teams match these ranges." in page(client, "/teams?season=2024&f=HR:999:")



def test_sort_by_any_stat(client, app):
    """Stathead's Sort By: ?sort= takes any stat in the catalog; one the view lacks joins as a column
    and sorts every page its own way round (K% lowest first for hitters); ?dir= turns it."""
    from web import queries, ranges
    with app.app_context():
        lines = queries.player_table("bat", 2024, 2024, "standard", "n", 200, "", "", "", "K%",
                                     cols=queries.columns("bat", "standard") + [ranges.columns_for("bat")["K%"]])[0]
    # K% counts for qualified hitters only: one short of 3.1 PA a team game is greyed and sorts last.
    k = {str(l["pid"]): None if "q" in l["fails"] else l.get("K%") for l in lines}

    def order(html):                                  # player ids, top to bottom (one plink a row)
        return re.findall(r'class="plink" href="/player/([^"]+)"', html[html.index('<tr data-name="'):])

    html = page(client, "/players?season=2024&min=200&sort=K%25")
    ids = order(html)
    assert len(ids) == rows(html) == len(k) > 300 and '<th data-key="K%"' in html
    known = [k[i] for i in ids if k.get(i) is not None]
    assert known == sorted(known) and [k.get(i) for i in ids[:len(known)]] == known
    assert 'id="sortby"' in html and '<option value="K%" selected>' in html
    known = [k[i] for i in order(page(client, "/players?season=2024&min=200&sort=K%25&dir=desc")) if k.get(i) is not None]
    assert known == sorted(known, reverse=True)
    assert page(client, "/players?season=2024&min=0&sort=HR").count('<th data-key="HR"') == 1
    html = page(client, "/teams?season=2024&sort=ISO")
    assert html.count('<th data-key="ISO"') == 1 and '<option value="ISO" selected>' in html


def test_long_tables_come_a_page_at_a_time(client, app):
    """200 rows a page by default (?per=), Prev/Next; sorting and Find cover every page."""
    from web import queries
    with app.app_context():
        everyone = queries.player_table("bat", 2024, 2024, "standard", "n", 0, "", "", "", "")[0]
    assert len(everyone) > 400
    html = client.get("/players?season=2024&min=0").get_data(as_text=True)
    assert rows(html) == 200 and "data-server-sort" in html and 'rel="next"' in html
    assert f"1&ndash;200 of {len(everyone):,} players" in html
    second = client.get("/players?season=2024&min=0&page=2").get_data(as_text=True)
    assert rows(second) == 200 and '<td class="rank">201</td>' in second
    # A column sorted the other way, across all pages: the fewest home runs first.
    low = client.get("/players?season=2024&min=0&sort=HR&dir=asc").get_data(as_text=True)
    least = min(l["HR"] for l in everyone if l.get("HR") is not None)
    first = re.search(r'<tr data-name="([^"]+)"', low).group(1)
    assert next(l for l in everyone if l["name"] == unescape(first))["HR"] == least
    # Find covers every page.
    found = client.get("/players?season=2024&min=0&find=judge").get_data(as_text=True)
    assert 'data-name="Aaron Judge"' in found and "data-server-sort" not in found
    assert rows(client.get("/players?season=2024&min=0&per=50").get_data(as_text=True)) == 50


# ---------- age filter ----------

def test_chart_age_filter(client):
    base = dict(view="player", kind="bat", x="wRC+", y="WAR", season=2024)
    everyone = _chart(client, **base)
    assert everyone and all(r["age"] for r in everyone)
    young = _chart(client, **base, age_max=25)
    assert young and len(young) < len(everyone) and all(r["age"] <= 25 for r in young)
    mid = _chart(client, **base, age_min=30, age_max=32)
    assert mid and all(30 <= r["age"] <= 32 for r in mid)
    assert {r["id"] for r in young}.isdisjoint({r["id"] for r in mid})
    assert _chart(client, **base, age_min=60) == []
    assert len(_chart(client, **base, age_min="x")) == len(everyone)   # junk is ignored
    # Era percentiles are ranked against the whole season, whatever the age filter shows.
    full = {r["id"]: r["x"] for r in _chart(client, **base, era=1)}
    for r in _chart(client, **base, era=1, age_max=25):
        assert r["x"] == full[r["id"]]


def test_chart_age_filter_over_a_span(client):
    span = dict(view="player", kind="bat", x="HR", y="PA", season=1955, to=2024, min=0)
    split = _chart(client, **span, split="season", age_max=24)
    assert split and all(r["age"] <= 24 for r in split)
    # Combined, only the seasons at those ages are added up: his total is the sum of his split dots.
    comb = {r["id"]: r for r in _chart(client, **span, age_max=24)}
    mine: dict = {}
    for r in split:
        mine.setdefault(r["id"], [0, 0])
        mine[r["id"]][0] += r["x"]; mine[r["id"]][1] += r["y"]
    assert comb and set(mine) <= set(comb)
    assert all(not comb[p]["y"] for p in set(comb) - set(mine))   # the rest never batted at those ages
    for pid, (hr, pa) in mine.items():
        assert (comb[pid]["x"], comb[pid]["y"]) == (hr, pa)
    # More than the unfiltered span would show can never appear: a total cannot grow.
    everything = {r["id"]: r for r in _chart(client, **span)}
    assert all(comb[p]["y"] <= everything[p]["y"] for p in comb)
    old = _chart(client, **span, age_min=35)
    assert old and all(r["age"] >= 35 for r in old)
    era = _chart(client, **span, era=1, age_min=35)
    assert all(r["age"] >= 35 for r in era)
    note = client.get("/api/chart?view=player&kind=bat&x=HR&y=PA&season=1955&to=2024&min=0&age_max=24").get_json()["notes"]
    assert any("ages" not in n and "age 24 and under" in n for n in note)


def test_rookie_rule():
    """The season he passed 130 AB or 50 IP (90 AB or 45 IP before 1971), running totals; all majors
    and AL/NL counted apart. {season: [AB, IP, AL/NL AB, AL/NL IP]}."""
    from web import db
    assert db.rookie_from({2011: [123, 0, 123, 0], 2012: [559, 0, 559, 0]}) == (2012, 2012)     # Mike Trout
    assert db.rookie_from({1945: [150, 0, 0, 0], 1947: [590, 0, 590, 0]}) == (1945, 1947)       # Jackie Robinson
    assert db.rookie_from({2020: [130, 0, 130, 0], 2021: [1, 0, 1, 0]}) == (2021, 2021)         # more than 130
    assert db.rookie_from({1965: [91, 0, 91, 0]}) == (1965, 1965)                               # 90 before 1971
    assert db.rookie_from({1970: [0, 40, 0, 40], 1971: [0, 9, 0, 9], 1972: [0, 2, 0, 2]}) == (1972, 1972)
    assert db.rookie_from({2023: [40, 0, 40, 0]}) == (None, None)                               # still a rookie
    assert db.rookie_from({2024: [0, 50.3333, 0, 50.3333]}) == (2024, 2024)                     # 50 1/3 innings


def test_in_years():
    from web import db
    assert db.in_years(1, 5, (5, 12)) and not db.in_years(1, 5, (6, 12))
    assert db.in_years(-5, -1, (8, 12)) and not db.in_years(-5, -1, (7, 12))   # his last five of twelve
    assert db.in_years(3, -2, (11, 12)) and not db.in_years(3, -2, (12, 12))
    assert db.in_years(None, None, (1, 1)) and not db.in_years(1, 1, None)


def test_chart_career_year_and_rookie(client, app):
    """The chart's career year and rookie filters. The fixtures hold 1955 and 2024 only, so every
    player there is in his first season: the rookie seasons are exactly those past the limits."""
    from web import db
    for season, ab_limit, ip_limit in ((2024, 130, 50), (1955, 90, 45)):
        for kind, stat, limit in (("bat", "AB", ab_limit), ("pit", "IP", ip_limit)):
            base = dict(view="player", kind=kind, x=stat, y="WAR", season=season, min=0)
            everyone = _chart(client, **base)
            assert everyone and all(r["yr"] == 1 for r in everyone)
            assert len(_chart(client, **base, yr_min=1, yr_max=1)) == len(everyone)
            assert len(_chart(client, **base, yr_min=-5, yr_max=-1)) == len(everyone)
            assert _chart(client, **base, yr_min=2) == []
            with app.app_context():
                passed = set()
                for k, s, lim in (("bat", "AB", ab_limit), ("pit", "IP", ip_limit)):
                    t = db._season_table(k, season, (s,))
                    passed |= {r["pid"] for i, r in enumerate(t.ident) if t.cols[s][i] > lim + 1e-4}
            rk = {r["id"] for r in _chart(client, **base, rookie="mlb")}
            assert rk and rk == {r["id"] for r in everyone} & passed, (season, kind)
            assert _chart(client, **base, rookie="0") == []
    assert len(_chart(client, view="player", kind="bat", x="HR", y="PA", season=2024, min=0, rookie="x", yr_min="junk")) == \
        len(_chart(client, view="player", kind="bat", x="HR", y="PA", season=2024, min=0))   # junk is ignored


def test_chart_career_year_over_a_span(client):
    span = dict(view="player", kind="bat", x="HR", y="PA", season=1955, to=2024, min=0)
    split = _chart(client, **span, split="season", rookie="1")
    assert split and all(r["yr"] == 1 for r in split)
    # Combined, only the rookie season is added up: his total is the sum of his split dots.
    comb = {r["id"]: r for r in _chart(client, **span, rookie="1")}
    mine: dict = {}
    for r in split:
        mine.setdefault(r["id"], [0, 0])
        mine[r["id"]][0] += r["x"]; mine[r["id"]][1] += r["y"]
    assert comb and set(mine) <= set(comb)
    for pid, (hr, pa) in mine.items():
        assert (comb[pid]["x"], comb[pid]["y"]) == (hr, pa)
    note = client.get("/api/chart?view=player&kind=bat&x=HR&y=PA&season=1955&to=2024&min=0&yr_min=1&yr_max=3&rookie=1").get_json()["notes"]
    assert any("from his 1st season to his 3rd, in his rookie season (AL/NL)" in n for n in note)


def test_team_highlight_follows_the_league(client, app):
    """With League set, a player lights only for clubs he played for in that league (the data counts
    only play in it): an NL chart never lights anyone for an AL club, and league_fids lists the clubs
    in the league so the note can say when a pick never played in it."""
    from web import queries
    from pipeline import teams as T
    base = dict(view="player", kind="bat", x="HR", y="PA", season=2024, min=0)
    with app.app_context():
        clubs = queries.team_seasons(2024)
        al = {r["teamid"] for code, r in clubs.items() if T.in_league(code, 2024, "AL")}
        nl = {r["teamid"] for code, r in clubs.items() if T.in_league(code, 2024, "NL")}
    assert al and nl and not al & nl
    everyone = _chart(client, **base)
    assert any(set(r["fids"]) & al and set(r["fids"]) & nl for r in everyone)   # traded across leagues
    for league, mine, other in (("AL", al, nl), ("NL", nl, al)):
        data = client.get("/api/chart?view=player&kind=bat&x=HR&y=PA&season=2024&min=0&league=" + league).get_json()
        rows = [dict(zip(data["fields"], r)) for r in data["rows"]]
        assert rows and all(set(r["fids"]) <= mine for r in rows), league
        assert set(data["league_fids"]) == mine
    assert client.get("/api/chart?view=player&kind=bat&x=HR&y=PA&season=2024&min=0").get_json()["league_fids"] is None
    # Each dot names the leagues and divisions he played in (Highlight: American League, AL East, ...),
    # following Count play in the same way.
    for r in everyone:
        assert r["lgs"] and set(r["lgs"]) <= {"AL", "NL", "AL East", "AL Central", "AL West", "NL East", "NL Central", "NL West"}
        assert ("AL" in r["lgs"]) == bool(set(r["fids"]) & al) and ("NL" in r["lgs"]) == bool(set(r["fids"]) & nl)
    nl_only = _chart(client, **base, league="NL")
    assert all(set(r["lgs"]) <= {"NL", "NL East", "NL Central", "NL West"} for r in nl_only)
    html = client.get("/chart?view=player").get_data(as_text=True)
    assert '<option value="AL" data-group>American League</option>' in html and '<option value="AL East" data-group>' in html
    assert '>Count play in</label>' in html and '<option value="NL">NL only</option>' in html


def test_trajectories_reuse_the_season_by_season_data(client):
    from web import charts
    split = dict(view="player", kind="bat", x="OPS", y="WAR", season=1955, to=2024, split="season")
    assert charts.payload_key({**split, "path": "1"}) == charts.payload_key(split)
    assert charts.payload_key({k: v for k, v in split.items() if k != "split"} | {"path": "1"}) == charts.payload_key(split)
    a, b = _chart(client, **split), _chart(client, **split, path=1)
    assert a == b and a
    # Qualified rows only, each meeting the season's own bar (the rows are built only for them).
    assert all(r["w"] >= 3.1 * 1 for r in a)


# ---------- catcher charts and career links (2026-12-03) ----------

def test_chart_payload_says_which_position(client):
    got = client.get("/api/chart?view=player&kind=bat&x=wRC%2B&y=WAR&season=2024&pos=C").get_json()
    assert got["pos"] == "C" and got["count"] > 0
    assert client.get("/api/chart?view=player&kind=bat&x=wRC%2B&y=WAR&season=2024").get_json()["pos"] == ""
    assert client.get("/api/chart?view=team&x=pit:ERA&y=bat:wRC%2B&season=2024&pos=C").get_json()["pos"] == ""


def test_player_page_links_to_career_charts(client):
    html = client.get(f"/player/{JUDGE}").get_data(as_text=True)
    assert 'id="career-charts"' in html and ">Career charts<" in html
    link = re.search(r'href="(/chart\?[^"]*)"[^>]*>Career charts', unescape(html)).group(1)
    assert "view=player" in link and "season=2024" in link and "find=Aaron" in link  # fixtures hold 2024 only
    assert "pos=" not in link
    assert client.get(link).status_code == 200


# ---------- era buttons (2026-12-03) ----------

def test_season_pickers_offer_eras_and_all_time(client):
    from web import eras
    got = eras.presets(1955, 2024)
    names = [e["name"] for e in got["eras"]]
    assert names[0] == "Integration" and names[-1] == "Statcast"          # clamped to the seasons on file
    assert got["eras"][0]["lo"] == 1955 and got["eras"][-1]["hi"] == 2024 and got["eras"][-1]["span"] == "2015\u201324"
    assert [q["name"] for q in got["quick"]] == ["2024", "Last 5", "All time"]
    # One season: the era row is there but hidden until Range; a range lights its era.
    one = client.get("/players?season=2024").get_data(as_text=True)
    assert re.search(r'class="eras" data-eras hidden', one)
    span = unescape(client.get("/players?season=1994&to=2005").get_data(as_text=True))
    assert 'data-eras hidden' not in span
    assert re.search(r'<a class="on" href="/players\?season=1994&to=2005"[^>]*>Steroid', span)
    chart = client.get("/chart").get_data(as_text=True)
    assert 'id="c-quick"' in chart and 'id="c-eras"' in chart and 'data-lo="1994" data-hi="2005"' in chart


# ---------- several names in Find (2026-12-03) ----------

def test_chart_find_takes_several_names(client):
    import json
    html = client.get("/chart?view=player&find=Aaron+Judge&find=Juan+Soto&find=").get_data(as_text=True)
    state = json.loads(unescape(re.search(r'<script type="application/json" id="c-state">(.*?)</script>', html, re.S).group(1)))
    assert state["find"] == ["Aaron Judge", "Juan Soto"] and 'id="c-find-chips"' in html
    one = client.get("/chart?find=Arraez").get_data(as_text=True)   # an old one-name link
    assert '"find": ["Arraez"]' in unescape(one) or '"find":["Arraez"]' in unescape(one)


JUDGE_HEAD, SOTO_HEAD = "c785dc6d213915cf.png", "a7bad35ebfc6b4c7.webp"     # tests/fixtures/photos/heads


def test_player_photos_are_kept_here_then_commons(client, con):
    # tests/fixtures/photos: Judge has MLB's headshot kept here, Soto ESPN's (MLB withholds his),
    # Kyle Tucker stands in for a player with neither (a Commons photo). 99999998/9 are not players.
    assert [tuple(r) for r in con.execute("SELECT pid, url, artist, license FROM photos ORDER BY pid")] == [
        (JUDGE, f"/heads/{JUDGE_HEAD}", "MLB", ""), (TUCKER, "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/"
         "Fixture_player.jpg/250px-Fixture_player.jpg", "Keith Allison", "CC BY-SA 2.0"),
        (SOTO, f"/heads/{SOTO_HEAD}", "ESPN", "")]
    html = page(client, f"/player/{TUCKER}")
    assert 'src="https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Fixture_player.jpg/250px-Fixture_player.jpg"' in html
    credit = re.search(r'<div class="line credit" id="photo-credit"[^>]*>(.*?)</div>', html).group(1)
    assert '<a href="https://commons.wikimedia.org/wiki/File:Fixture_player.jpg"' in credit and ">Keith Allison</a>" in credit
    assert '<a href="https://creativecommons.org/licenses/by-sa/2.0" rel="license">CC BY-SA 2.0</a>' in credit
    judge = page(client, f"/player/{JUDGE}")
    assert f'<img class="photo" src="/heads/{JUDGE_HEAD}"' in judge and "photo-credit" not in judge
    soto = page(client, f"/player/{SOTO}")
    assert f'src="/heads/{SOTO_HEAD}"' in soto and "title=\"ESPN's headshot" in soto and "photo-credit" not in soto
    nobody = page(client, f"/player/{OHTANI}")      # no photo of any kind: the site's own silhouette
    assert 'src="/static/silhouette.svg?v=' in nobody
    for html in (judge, soto, nobody, page(client, f"/player/{TUCKER}")):
        assert "mlbstatic" not in html and "espncdn" not in html


def test_kept_headshots_are_served_for_good(client, data_root):
    import shutil
    folder = data_root / "photos" / "heads"
    folder.mkdir(parents=True, exist_ok=True)
    for name in (JUDGE_HEAD, SOTO_HEAD):
        shutil.copy(FIXTURES / "photos" / "heads" / name, folder / name)
    got = client.get(f"/heads/{JUDGE_HEAD}")
    assert got.status_code == 200 and got.mimetype == "image/png"
    assert got.get_data() == (FIXTURES / "photos" / "heads" / JUDGE_HEAD).read_bytes()
    assert got.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert client.get(f"/heads/{SOTO_HEAD}").mimetype == "image/webp"
    for bad in ("0000000000000000.png", "baseball.sqlite", "..%2Fbaseball.sqlite", "C785DC6D213915CF.png"):
        assert client.get(f"/heads/{bad}").status_code == 404, bad


def test_a_database_without_photos_shows_the_silhouette(data_root, tmp_path):
    """New code serving a database built before the photos table (before the updater rebuilds it)."""
    import shutil
    from web import create_app
    shutil.copy(data_root / "baseball.sqlite", tmp_path / "baseball.sqlite")
    c = sqlite3.connect(tmp_path / "baseball.sqlite")
    c.execute("DROP TABLE photos")
    c.commit()
    c.close()
    old = create_app(tmp_path).test_client()
    html = page(old, f"/player/{TUCKER}")
    assert "silhouette.svg" in html and "photo-credit" not in html and "mlbstatic" not in html


# ---------- stat ranges on the chart (2026-12-03) ----------

def _ids(rows):
    return {(r["id"], r.get("season")) for r in rows}


def test_chart_stat_range_matches_the_stat_on_an_axis(client):
    """?f= on a chart keeps the same points as putting the stat on an axis and cutting by hand."""
    got = _chart(client, view="player", kind="bat", x="wRC+", y="WAR", season=2024, f="HR:20:")
    ref = _chart(client, view="player", kind="bat", x="HR", y="wRC+", season=2024)
    assert got and _ids(got) == _ids(r for r in ref if r["x"] >= 20) != _ids(ref)
    assert all(r["f0"] >= 20 for r in got)
    # A percentage is typed as the table shows it (K% 20 = 20.0%); junk and reversed ends are fixed.
    kp = _chart(client, view="player", kind="bat", x="wRC+", y="WAR", season=2024, f="nope:1:,K%:x:,K%::20")
    ref = _chart(client, view="player", kind="bat", x="K%", y="wRC+", season=2024)
    assert kp and _ids(kp) == _ids(r for r in ref if round(r["x"] * 100, 1) <= 20)
    assert _ids(_chart(client, view="player", kind="bat", x="wRC+", y="WAR", season=2024, f="HR:30:20")) == \
        _ids(_chart(client, view="player", kind="bat", x="wRC+", y="WAR", season=2024, f="HR:20:30"))
    # Innings as box scores write them: 100.1 is 100 1/3.
    ip = _chart(client, view="player", kind="pit", x="FIP", y="ERA", season=2024, min=0, f="IP:100.1:")
    ref = _chart(client, view="player", kind="pit", x="IP", y="ERA", season=2024, min=0)
    assert ip and _ids(ip) == _ids(r for r in ref if round(r["x"] * 3) / 3 >= 100 + 1 / 3 - 1e-9)


def test_chart_stat_range_over_a_span_era_and_teams(client):
    span = dict(view="player", kind="bat", x="wRC+", y="WAR", season=1955, to=2024, min=0)   # fixtures: 1955 and 2024 only
    totals = {r["id"]: r["x"] for r in _chart(client, view="player", kind="bat", x="HR", y="PA", season=1955, to=2024, min=0)}
    # Era-adjusted, combined: the axes stay percentiles; the range is on the span's HR total.
    era = _chart(client, **span, era=1, f="HR:10:")
    everyone = _chart(client, **span, era=1)
    assert len(everyone) > len(era) > 0
    assert {r["id"] for r in era} == {r["id"] for r in everyone if (totals.get(r["id"]) or 0) >= 10}
    assert all(r["f0"] == totals[r["id"]] for r in era) and all(0 <= r["x"] <= 100 for r in era)
    # Teams: the side goes first, and the label says it.
    data = client.get("/api/chart?view=team&x=pit:ERA%2B&y=bat:wRC%2B&season=2024&f=bat:HR:200:").get_json()
    teams = [dict(zip(data["fields"], r)) for r in data["rows"]]
    ref = _chart(client, view="team", x="bat:HR", y="bat:wRC%2B".replace("%2B", "+"), season=2024)
    assert {r["team"] for r in teams} == {r["team"] for r in ref if r["x"] >= 200}
    assert data["ranges"] == [{"key": "bat:HR", "field": "f0", "fmt": data["ranges"][0]["fmt"], "name": data["ranges"][0]["name"],
                               "label": "Hitting HR", "lo": 200.0, "hi": None}]
    # The chart page keeps ?f= for the script and is laid out like a Stathead finder.
    html = client.get("/chart?view=player&f=HR:30:").get_data(as_text=True)
    assert '"f": "HR:30:"' in unescape(html) or '"f":"HR:30:"' in unescape(html)
    for part in ('id="c-search-text"', 'id="c-criteria-toggle"', '>Statistical filters <small>', '>Team filters<',
                 '>Biographical filters<', 'id="c-range-rows"', 'id="c-age-quick"', 'id="c-results"', 'id="c-csv"',
                 'id="c-yr_min"', 'id="c-yr_max"', 'id="c-yr-quick"', 'id="c-rookie"', 'data-sec="bio"'):
        assert part in html
    assert html.count('class="ccol ') == 3   # three columns that stack their own sections
    assert 'id="c-board"' not in html and 'class="card results"' not in html   # .results is the search dropdown
    # The cache tells ranges apart.
    from web import charts
    assert charts.payload_key({"f": "HR:30:"}) != charts.payload_key({"f": "HR:20:"})
