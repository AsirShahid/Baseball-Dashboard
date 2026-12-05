"""The Compare page: its board, the Share card and the charts by age (fixture seasons 1955 and 2024)."""
from __future__ import annotations

import re
from html import unescape

from test_site import JUDGE, OHTANI, SKUBAL, app, client, data_root, page  # noqa: F401  (its fixtures and database)


def test_compare_board(client):
    """A column per pick (name, team, a remove link), a bar under every number, the row's best
    marked, the card the Share button makes its image from, and the charts by age."""
    html = unescape(page(client, f"/compare?p={JUDGE},{OHTANI}&season=2024"))
    assert html.count('class="cmp-who') == 2 and "<title>Aaron Judge vs Shohei Ohtani" in html
    assert f'href="/compare?p={OHTANI}&season=2024" title="Remove Aaron Judge"' in html
    assert 'class="tlink" href="/team/NYY?season=2024"' in html and '<div class="cmp-ctx">Batting · 2024</div>' in html
    board = html[html.index('<table class="cmp-table">'):html.index("</table>")]
    row = lambda head: board[board.index(f"<b>{head}</b>"):].split("</tr>")[0]
    assert re.search(r'<td class="c1 best"><span class="v">58</span>', row("HR"))          # Judge's 58 homers
    assert re.search(r'<td class="c2 best"><span class="v">59</span>', row("SB"))          # Ohtani's 59 steals
    assert 'style="left:0.0%;width:100.0%"' in row("HR") and board.count('class="bar') == board.count('class="v"')
    # Judge's -0.5 base running runs against Ohtani's 9.7: zero is the mark in the middle of both bars.
    assert ('<span class="v">-0.5</span><span class="bar mid"><i class="neg" style="right:50.0%;width:2.4%"></i></span>' in row("BaseRunning")
            and '<span class="v">9.7</span><span class="bar mid"><i style="left:50.0%;width:50.0%"></i></span>' in row("BaseRunning"))
    assert 'class="bar mid"' not in row("HR") and html.count('class="zero"') == 3     # the card: two marks for base running, one for fielding
    assert "largest. A mark in the middle of a bar is zero: a positive runs right of it, a negative left. Totals" in html
    assert '<svg id="cmp-card"' in html and ">58</text>" in html and 'id="cmp-share"' in html
    for name in ("compare.css", "chartimage.js", "compare.js"):
        assert f"/static/{name}?v=" in html
    assert "fWAR by age" in html and "wRC+ by age" in html and 'class="chart trend"' in html
    assert "\u2014" not in html


def test_compare_a_pick_with_no_line_and_the_empty_page(client):
    html = unescape(page(client, f"/compare?p={JUDGE},{SKUBAL}&kind=pit&season=2024"))
    board = html[html.index('<table class="cmp-table">'):html.index("</table>")]
    rows = board.count("<tr>") - 1
    assert "No pitching in 2024" in board and board.count('class="v none"') == rows   # Judge: a column of dashes
    assert '<span class="v">2.39</span>' in board and " best" not in board             # Skubal's ERA; nobody to beat
    assert "Pitching · 2024" in html and "ERA+ by age" in html
    spans = unescape(page(client, f"/compare?p={JUDGE},{OHTANI}"))
    assert "Batting · All seasons" in spans
    empty = page(client, "/compare")
    assert 'id="cmp-share"' not in empty and "compare.js" not in empty and "Babe Ruth vs Ted Williams" in empty


def test_compare_photo_rule(app, monkeypatch):
    """A headshot kept on this server shows; a Commons photo never does (it needs the credit line
    only the player page carries); a player with neither gets his initials."""
    from web import charts, queries
    monkeypatch.setattr(queries, "photos", lambda: {
        1: {"url": "https://thumb.wikimedia.org/x.jpg", "page": "https://commons.wikimedia.org/wiki/File:x.jpg"},
        2: {"url": "/heads/0123456789abcdef.png", "page": ""}, 3: {"url": "/heads/fedcba9876543210.webp", "page": None}})
    assert charts._compare_photo(1) is None and charts._compare_photo(4) is None
    assert charts._compare_photo(2) == "/heads/0123456789abcdef.png" and charts._compare_photo(3) == "/heads/fedcba9876543210.webp"


def test_compare_trends_by_age(app):
    from web import charts
    with app.test_request_context("/compare"):
        ages, trends = charts._compare_trends([{"pid": JUDGE, "name": "Aaron Judge"}, {"pid": OHTANI, "name": "Shohei Ohtani"}], "bat")
    assert ages == ["29", "30", "31", "32"]                                   # Ohtani was 29 in 2024, Judge 32
    titles = [title for title, _, _ in trends]
    assert titles == ["fWAR by age", "wRC+ by age", "Home runs by age"]
    homers = dict((name, line) for name, _, line in trends[2][1])
    assert homers["Aaron Judge"] == [None, None, None, 58.0] and homers["Shohei Ohtani"] == [54.0, None, None, None]


def test_compareboard_marks_bars_and_card():
    from web import compareboard
    people = [{"name": name, "href": "/", "remove": "/"} for name in ("Ann One", "Bo Two", "Cy")]
    board = compareboard.build(people, [
        {"head": "HR", "name": "Home runs", "better": True, "values": [30.12, 30.07, 20.0], "texts": ["30.1", "30.1", "20.0"]},
        {"head": "ERA", "name": "", "better": False, "values": [3.0, 2.0, None], "texts": ["3.00", "2.00", ""]},
        {"head": "BaseRunning", "name": "", "better": True, "values": [5.0, -5.0, 0.0], "texts": ["5.0", "-5.0", "0.0"]},
        {"head": "G", "name": "", "better": True, "values": [10, 10, 10], "texts": ["10", "10", "10"]},
    ], sub="2024")
    homers, era, running, games = board["rows"]
    assert [cell["best"] for cell in homers["cells"]] == [True, True, False]           # as shown: both read 30.1
    assert [cell and cell["best"] for cell in era["cells"]] == [False, True, None]     # lower wins; no cell for a gap
    assert [(cell["left"], cell["width"]) for cell in running["cells"]] == [(50.0, 50.0), (0.0, 50.0), (50.0, 0.0)]
    assert not any(cell["best"] for cell in games["cells"])                            # all the same: no winner
    assert board["title"] == "Ann One vs Bo Two vs Cy" and [p["initials"] for p in board["entries"]] == ["AO", "BT", "C"]
    card = str(board["card"])
    assert card.startswith('<svg id="cmp-card"') and card.count(">30.1</text>") == 2 and ">Ann One</text>" in card
    assert compareboard.build([], [])["card"] == ""


def test_a_row_with_a_negative_is_drawn_around_a_zero_mark():
    """Base running, fielding and +/- go below zero. Such a row puts zero in the middle of every
    bar's track, with a mark: a positive runs right of it, a negative left. It used to run from the
    row's lowest value to its highest with nothing marking zero, so -9.1 and +21.7 looked like 30%
    and 70% of one bar."""
    from web import compareboard
    people = [{"name": name, "href": "/", "remove": "/"} for name in ("Aaron Judge", "Shohei Ohtani")]
    row = lambda head, values, texts: {"head": head, "name": "", "better": True, "values": values, "texts": texts}
    board = compareboard.build(people, [
        row("BaseRunning", [-9.1, 21.7], ["-9.1", "21.7"]), row("Fielding", [39.3, -0.04], ["39.3", "0.0"]),
        row("Def", [-50.0, -120.0], ["-50.0", "-120.0"]), row("Off", [-3.0, -0.01], ["-3.0", "0.0"]),
        row("WAR", [63.4, 39.6], ["63.4", "39.6"]),
    ], note="Green: the best. Bars: each number against the row's largest. Totals.")
    where = lambda line: [(cell["left"], cell["width"], cell["right"]) for cell in line["cells"]]
    running, fielding, defense, offense, war = board["rows"]
    # +21.7 fills the right half; -9.1 is 9.1/21.7 of the left half, held at the mark by its right end.
    assert running["zero"] == 50.0 and where(running) == [(29.0, 21.0, 50.0), (50.0, 50.0, None)]
    assert defense["zero"] == 50.0 and where(defense) == [(29.2, 20.8, 50.0), (0.0, 50.0, 50.0)]    # both below zero: both left
    assert offense["zero"] == 50.0 and where(offense) == [(0.0, 50.0, 50.0), (50.0, 0.0, None)]     # reads 0.0: the mark alone
    # -0.04 reads "0.0": nobody sees a negative, so the row stays an ordinary one, from the left edge.
    assert fielding["zero"] is None and where(fielding) == [(0.0, 100.0, None), (0.0, 0.0, None)]
    assert war["zero"] is None and where(war) == [(0.0, 100.0, None), (0.0, 62.5, None)]
    assert board["note"] == ("Green: the best. Bars: each number against the row's largest. "
                             "A mark in the middle of a bar is zero: a positive runs right of it, a negative left. Totals.")
    card = str(board["card"])
    assert card.count('class="zero"') == 6                                        # three rows around zero, two picks
    # Two picks: a 150-wide track centred on 225.5 and 440.5. Judge's bar ends at his mark; Ohtani's starts at his.
    assert '<rect x="194.0" y="158" width="31.5" height="4" rx="2" fill="#f97316"/>' in card
    assert '<rect x="440.5" y="158" width="75.0" height="4" rx="2" fill="#38bdf8"/>' in card
    assert '<line class="zero" x1="225.5" x2="225.5" y1="156" y2="164"' in card and '<line class="zero" x1="440.5" x2="440.5" y1="156"' in card
    plain = compareboard.build(people, [row("HR", [1.0, 2.0], ["1", "2"])], note="Bars: against the largest.")
    assert plain["note"] == "Bars: against the largest." and 'class="zero"' not in str(plain["card"])
    assert compareboard.build(people, [row("BsR", [-1.0, 2.0], ["-1.0", "2.0"])])["note"] == compareboard.ZERO_NOTE
