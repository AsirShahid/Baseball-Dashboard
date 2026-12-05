"""Awards and the Hall of Fame: the reader (pipeline/honors.py), what a page shows of them
(web/honors.py) and the two pages that show it."""
from __future__ import annotations

import csv
import gzip
import json
import sqlite3
from html import unescape

import pytest

from test_site import JUDGE, OHTANI, app, client, data_root, page  # noqa: F401  (its fixtures and database)

from pipeline import honors as H
from web import compareboard, honors


def _hof_row(year, bid, name, role):
    return (f'<tr ><th scope="row" class="left " data-stat="year_ID" ><a href="/awards/hof_{year}.shtml">{year}</a></th>'
            f'<td class="left " data-append-csv="{bid}" data-stat="player" csk="x" ><a href="/players/x/{bid}.shtml">{name}</a></td>'
            f'<td class="center " data-stat="votedBy" >BBWAA</td><td class="left " data-stat="category_hof" csk="y" >{role}</td></tr>')


HOF_PAGE = ('<table id="hof"><thead><tr><th>Year</th></tr></thead><tbody>'
            + _hof_row(1936, "ruthba01", "Babe Ruth", "Player") + _hof_row(2014, "torrejo01", "Joe Torre", "Manager")
            + _hof_row(1972, "gibsojo99", "Josh Gibson", "Player") + _hof_row(1999, "willijo99", "Joe Williams", "Player")
            + _hof_row(1996, "fostebi99", "Bill Foster", "Player") + _hof_row(1981, "fosteru99", "Rube Foster", "Pioneer/Executive")
            + _hof_row(1944, "landike99", "Kenesaw Mountain Landis", "Pioneer/Executive")
            + _hof_row(2022, "oneilbu99", "Buck O&#39;Neil", "Pioneer/Executive") + "</tbody></table>")
PLAYERS = [  # (pid, name, mlbam, first, last)
    (1, "Babe Ruth", 121578, 1914, 1935), (2, "Joe Torre", 123406, 1960, 1977), (3, "Josh Gibson", None, 1930, 1946),
    (4, "Joe Williams", None, 1923, 1932), (5, "Joe Williams", None, 1939, 1939), (6, "Willie Foster", None, 1923, 1937),
    (7, "Rube Foster", 114366, 1913, 1917), (8, "Buck O'Neil", None, 1937, 1948)]


def _bwar(folder, rows):
    folder.mkdir(parents=True, exist_ok=True)
    for name in H.BWAR_FILES:
        with gzip.open(folder / name, "wt", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["name_common", "mlb_ID", "player_ID", "year_ID"])
            writer.writerows(rows if name == H.BWAR_FILES[0] else [])
    return folder


def test_recipients_and_the_hall_of_fame_list_are_read():
    payload = {"awards": [{"season": "1960", "date": "1960-07-11", "player": {"id": 1}},
                          {"season": "1960", "date": "1960-07-13", "player": {"id": 1}},
                          {"season": "2018", "player": {"id": 2}}, {"season": "x", "player": {"id": 3}}, {"season": "2020"}]}
    assert H.parse_recipients(payload) == [(1960, 1), (1960, 1), (2018, 2)]        # both All-Star Games of 1960 count
    members = H.parse_hof(HOF_PAGE)
    assert len(members) == 8 and members[0] == {"id": "ruthba01", "name": "Babe Ruth", "year": 1936, "as": "Player"}
    assert members[1]["as"] == "Manager" and members[-1]["name"] == "Buck O'Neil"


def test_hall_of_fame_members_are_matched_by_id_then_by_name_and_seasons(tmp_path):
    people = H.bwar_people(_bwar(tmp_path / "bwar", [
        ["Babe Ruth", "121578", "ruthba01", "1920"], ["Joe Torre", "123406", "torrejo01", "1971"],
        ["Josh Gibson", "NULL", "gibsojo99", "1930"], ["Josh Gibson", "NULL", "gibsojo99", "1946"],
        # Baseball-Reference has an MLB id for him; FanGraphs' database row does not.
        ["Joe Williams", "816563", "willijo99", "1923"], ["Joe Williams", "816563", "willijo99", "1932"],
        ["Bill Foster", "819488", "fostebi99", "1923"], ["Bill Foster", "819488", "fostebi99", "1937"],
        ["Buck O'Neil", "NULL", "oneilbu99", "1937"], ["Buck O'Neil", "NULL", "oneilbu99", "1948"],
        ["Rube Foster", "114366", "fosteru01", "1915"]]))
    hall, notes = H.match_hall(H.parse_hof(HOF_PAGE), PLAYERS, people)
    assert hall == {1: [1936, "Player"], 2: [2014, "Manager"], 3: [1972, "Player"],
                    4: [1999, "Player"],            # the Joe Williams of 1923 to 1932, not the one of 1939
                    6: [1996, "Player"],            # Bill Foster is "Willie Foster" on FanGraphs
                    8: [2022, "Pioneer/Executive"]}
    assert 7 not in hall                            # the pitcher Rube Foster is not the Hall of Fame's Rube Foster
    assert notes == []                              # Landis and the other Rube Foster never played: nothing to report


def test_build_counts_every_award_and_joins_on_the_mlb_id(tmp_path):
    db = tmp_path / "baseball.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE players(pid INTEGER PRIMARY KEY, name TEXT, mlbam INT, first INT, last INT)")
    con.executemany("INSERT INTO players VALUES (?, ?, ?, ?, ?)", PLAYERS)
    con.commit()
    con.close()
    one = lambda season, mlbam: {"season": str(season), "player": {"id": mlbam}}
    recipients = {"ALAWARD": {"awards": [one(1923, 121578)]}, "WSCHAMP": {"awards": [one(1927, 121578), one(1923, 121578)]},
                  "ALAS": {"awards": [one(1933, 121578), one(1934, 121578)]}, "NLAS": {"awards": [one(1963, 123406)]},
                  "NLMVP": {"awards": [one(1971, 123406), one(1971, 999)]}, "MLBAFIRST": {"awards": [one(2019, 123406)]}}
    data, report = H.build(recipients, HOF_PAGE, db, _bwar(tmp_path / "bwar", [["Babe Ruth", "121578", "ruthba01", "1920"],
                                                                               ["Joe Torre", "123406", "torrejo01", "1971"]]))
    assert data["players"]["1"] == {"mvp": [1923], "ws": [1923, 1927], "allstar": [1933, 1934], "hof": [1936, "Player"]}
    assert data["players"]["2"] == {"mvp": [1971], "allstar": [1963], "allmlb1": [2019], "hof": [2014, "Manager"]}
    assert report["awards"] == 9 and report["not_in_database"] == 1 and report["hall"] == 2
    assert data["hall"] == "National Baseball Hall of Fame" and [k["key"] for k in data["kinds"]][:3] == ["ws", "mvp", "cy"]


def test_the_hall_of_fame_page_is_read_as_utf8_and_kept_for_a_month(tmp_path):
    """Baseball-Reference serves the page without a charset; read as Latin-1, "José Méndez"
    became "JosÃ© MÃ©ndez" and matched nobody."""
    body = ('<table id="hof"><tbody>' + _hof_row(2006, "mendejo99", "José Méndez", "Player") + "</tbody></table>").encode("utf-8")

    class Response:
        content, encoding = body, "ISO-8859-1"
        text = body.decode("latin-1")

        def raise_for_status(self):
            pass

    class Session:
        calls = 0

        def get(self, url, **kwargs):
            Session.calls += 1
            assert url == H.HOF_URL
            return Response()

    assert H.parse_hof(H._hof_page(tmp_path, Session()))[0]["name"] == "José Méndez"
    assert H.parse_hof(H._hof_page(tmp_path, Session()))[0]["name"] == "José Méndez" and Session.calls == 1   # the copy on disk


@pytest.fixture
def honored(tmp_path, monkeypatch):
    """honors.json for the fixture's Judge and Ohtani, in a folder of its own."""
    path = tmp_path / "honors.json"
    path.write_text(json.dumps({"updated": "2026-12-05", "hall": H.HALL, "kinds": H.KINDS, "players": {
        str(JUDGE): {"hof": [2035, "Player"], "mvp": [2022, 2024, 2025], "roy": [2017], "allstar": [2017, 2018, 2021, 2022, 2023],
                     "ss": [2017, 2021], "allmlb1": [2021, 2022], "allmlb2": [2023]},
        str(OHTANI): {"hof": [2040, "Manager"], "ws": [2024, 2025], "mvp": [2021, 2023], "allstar": [2021, 2022], "gg": [1957]}}}))
    monkeypatch.setattr(honors, "where", lambda: path)
    return path


def test_player_page_shows_the_hall_of_fame_marker_and_what_he_won(client, honored):
    html = unescape(page(client, f"/player/{JUDGE}"))
    assert "/static/honors.css?v=" in html
    assert 'class="hof" title="National Baseball Hall of Fame, inducted 2035"' in html and "Hall of Fame 2035</span></h1>" in html
    assert '<b><span class="n">3×</span> MVP</b><span class="y">2022, 2024, 2025</span>' in html
    assert '<b>Rookie of the Year</b><span class="y">2017</span>' in html          # one award: no count
    assert '<b><span class="n">5×</span> All-Star</b><span class="y">2017, 2018, 2021–2023</span>' in html
    assert '<b><span class="n">3×</span> All-MLB</b><i>2 First, 1 Second</i>' in html
    assert "Chalmers Award" in html                                                # the MVP chip's hover line
    manager = unescape(page(client, f"/player/{OHTANI}"))                          # inducted as a manager: said so
    assert "Hall of Fame 2040 · manager</span></h1>" in manager and "inducted 2040 as a manager" in manager
    honored.unlink()                                                               # no file: the page is as before
    plain = page(client, f"/player/{JUDGE}")
    assert 'class="hof"' not in plain and 'class="honors"' not in plain and "<h1>Aaron Judge</h1>" in plain


def test_compare_lists_career_honors_under_the_stats(client, honored):
    html = unescape(page(client, f"/compare?p={JUDGE},{OHTANI}&season=2024"))
    assert '<tr class="cmp-sec"><th scope="rowgroup" colspan="3">Career honors</th></tr>' in html
    rows = html.split('class="cmp-sec"')[1].split("</tbody>")[0]
    heads = [part.split("</b>")[0] for part in rows.split("<b>")[1:]]
    assert heads == ["WS titles", "MVP", "All-Star", "Gold Glove", "Silver Slugger"]   # no Cy Young; Rookie of the Year has no row
    row = lambda head: rows[rows.index(f"<b>{head}</b>"):].split("</tr>")[0]
    assert '<td class="c1 best"><span class="v">3</span>' in row("MVP") and '<td class="c2 best"><span class="v">2</span>' in row("WS titles")
    assert '<td class="c1"><span class="v">0</span>' in row("WS titles")
    assert html.count('class="cmp-hof"') == 2 and ">CAREER HONORS</text>" in html and ">Hall of Fame 2040 · manager</text>" in html
    assert "Baseball-Reference (bWAR, Hall of Fame), MLB (awards)" in html
    honored.unlink()
    plain = unescape(page(client, f"/compare?p={JUDGE},{OHTANI}&season=2024"))
    assert "cmp-sec" not in plain and "cmp-hof" not in plain and 'data-source="Data: FanGraphs, Baseball-Reference (bWAR)"' in plain


def test_a_dash_not_a_zero_for_an_award_that_came_after_his_career(tmp_path, monkeypatch):
    path = tmp_path / "honors.json"
    path.write_text(json.dumps({"kinds": H.KINDS, "players": {
        "1": {"ws": [1923, 1927], "allstar": [1933]}, "2": {"ss": [1980, 1981], "gg": [1957]}, "3": {}}}))
    monkeypatch.setattr(honors, "where", lambda: path)
    rows = honors.board_rows([1, 2, 3], [1935, 1990, 2020])
    assert rows[0] == {"section": "Career honors"} and [r["head"] for r in rows[1:]] == ["WS titles", "All-Star", "Gold Glove", "Silver Slugger"]
    assert rows[4]["values"] == [None, 2.0, 0.0] and rows[4]["texts"] == ["", "2", "0"]     # Ruth retired in 1935; first given 1980
    assert rows[3]["values"] == [None, 1.0, 0.0] and rows[1]["values"] == [2.0, 0.0, 0.0]
    assert honors.board_rows([3]) == [] and honors.of(3) is None and honors.hall(1) is None
    assert honors.years_text([1959, 1959, 1960, 1960, 1961, 1961, 1965]) == "1959–1961, 1965"


def test_board_and_card_carry_a_section_heading_and_the_hall_of_fame():
    people = [{"name": "Ann One", "href": "/", "remove": "/", "hof": {"text": "Hall of Fame 2009", "short": "HOF 2009", "title": "t"}},
              {"name": "Bo Two", "href": "/", "remove": "/"}]
    board = compareboard.build(people, [
        {"head": "HR", "name": "", "better": True, "values": [30.0, 20.0], "texts": ["30", "20"]},
        {"section": "Career honors"},
        {"head": "MVP", "name": "", "better": True, "values": [3.0, None], "texts": ["3", ""]}])
    assert [row.get("section") for row in board["rows"]] == [None, "Career honors", None]
    card = str(board["card"])
    assert ">CAREER HONORS</text>" in card and ">Hall of Fame 2009</text>" in card and card.count(">3</text>") == 1
