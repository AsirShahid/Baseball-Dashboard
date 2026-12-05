"""Salaries, contracts and transactions: the readers (pipeline/ledger.py), the file
(pipeline/ledgerdb.py), what a page shows of it (web/ledger.py) and the player page."""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import json
import sqlite3
from html import unescape

import pytest

from test_site import JUDGE, OHTANI, app, client, data_root, page  # noqa: F401  (its fixtures and database)

from pipeline import ledger as L, ledgerdb
from web import ledger

NAMES = L.ClubNames(
    "NYA,NYA,AL,,New York,Highlanders,,4/22/1903,10/5/1912,New York,NY\r\n"
    "NYA,NYA,AL,,New York,Yankees,,4/10/1913,,New York,NY\r\n"
    "BOS,BOS,AL,,Boston,Red Sox,,4/14/1908,,Boston,MA\r\n"
    "TEX,TEX,AL,W,Texas,Rangers,,4/15/1972,,Arlington,TX\r\n"
    "ATL,BSN,NL,,Boston,Braves,,4/11/1912,9/29/1935,Boston,MA\r\n"
    "SEA,SEA,AL,W,Seattle,Mariners,,4/6/1977,,Seattle,WA\r\n",
    '"PTF","FL","Pittsburgh","Rebels","1914","1915"\r\n"SLA","AL","St. Louis","Browns","1902","1953"\r\n')
PEOPLE = {"ruthb101": "Babe Ruth", "rodra001": "Alex Rodriguez", "soria001": "Alfonso Soriano", "ariaj001": "Joaquín Arias",
          "jumpj101": "Joe Jumper"}


def _row(day, ident, player, kind, origin="", origin_lg="", target="", target_lg="", phase="", number="", pick="", info="", second=""):
    return [day, "", "", second, "", ident, player, kind, origin, origin_lg, target, target_lg, phase, number, pick, info]


RECORDS = [
    _row("19140709", "1", "ruthb101", "P ", "Baltimore", "(International)", "BOS", "AL", info="more than $25000"),
    _row("19191226", "2", "ruthb101", "P ", "BOS", "AL", "NYA", "AL", info="$100000"),
    _row("19350226", "3", "ruthb101", "R ", "NYA", "AL"),
    _row("19350226", "4", "ruthb101", "F ", target="BSN", target_lg="NL"),
    _row("19930603", "5", "rodra001", "Da", target="SEA", target_lg="AL", number="1", pick="1", second="19930830"),
    _row("20001030", "6", "rodra001", "Fg", "SEA", "AL"),
    _row("20040216", "7", "", "T ", "TEX", "AL", "NYA", "AL", info="$"),
    _row("20040216", "7", "rodra001", "T ", "TEX", "AL", "NYA", "AL"),
    _row("20040216", "7", "soria001", "T ", "NYA", "AL", "TEX", "AL"),
    _row("20040423", "7", "ariaj001", "T ", "NYA", "AL", "TEX", "AL"),
    _row("20040216", "7", "Some Prospect", "T ", "NYA", "AL", "TEX", "AL"),
    _row("19140000", "8", "jumpj101", "J ", "SLA", "AL", "PTF", "FL"),
    _row("19670606", "9", "jumpj101", "Dn", target="NYA", target_lg="AL", phase="S", number="12"),
    _row("20130606", "10", "rodra001", "R ", "NYA", "AL"),                       # 2010 on comes from MLB's wire, not from here
]


def test_retrosheet_records_become_sentences():
    moves = L.retrosheet_moves(RECORDS, NAMES, PEOPLE)
    by = {}
    for player, day, order, kind, text in sorted(moves, key=lambda move: (move[1], move[2])):
        by.setdefault(player, []).append((day, kind, text))
    assert by["ruthb101"] == [
        ("1914-07-09", "Purchased", "Purchased by the Boston Red Sox from Baltimore (International) for more than $25,000."),
        ("1919-12-26", "Purchased", "Purchased by the New York Yankees from the Boston Red Sox for $100,000."),
        ("1935-02-26", "Released", "Released by the New York Yankees."),
        ("1935-02-26", "Signed", "Signed as a free agent with the Boston Braves.")]
    assert by["rodra001"] == [
        ("1993-06-03", "Draft", "Drafted by the Seattle Mariners in the 1st round (1st pick) of the June 1993 amateur draft; signed Aug 30, 1993."),
        ("2000-10-30", "Free agent", "Granted free agency by the Seattle Mariners."),
        ("2004-02-16", "Trade", "Traded by the Texas Rangers to the New York Yankees with cash for Alfonso Soriano, "
                                "Joaquín Arias (sent Apr 23, 2004) and Some Prospect.")]
    # The player to be named: the men who went first are not dated, the deal is.
    assert by["ariaj001"] == [("2004-04-23", "Trade", "Traded by the New York Yankees to the Texas Rangers with Alfonso Soriano and Some Prospect "
                                                      "for cash and Alex Rodriguez, completing the trade of Feb 16, 2004.")]
    # A club that is gone is named from the list of every code; a year with no date keeps its zeros.
    assert by["jumpj101"] == [("1914-00-00", "Jumped", "Jumped from the St. Louis Browns to the Pittsburgh Rebels."),
                              ("1967-06-06", "Draft", "Drafted by the New York Yankees in the 12th round of the June 1967 amateur draft, "
                                                      "secondary phase, but did not sign.")]
    assert "Some Prospect" not in by                                            # never reached the majors: no page to show it on
    assert NAMES.at("NYA", "1905-06-01") == "New York Highlanders" and NAMES.at("NYA", "1912-12-01") == "New York Highlanders"
    assert NAMES.at("NYA", "1890-01-01") == "New York Highlanders" and NAMES.at("XXX", "1950-01-01") is None
    assert L.dollars("$") == "cash" and L.dollars("$30000 plus a player to be named") == "$30,000 plus a player to be named"
    assert L.listing(["a"]) == "a" and L.listing(["a", "b", "c"]) == "a, b and c" and L.listing([]) == ""


def test_wire_items_are_labelled_and_housekeeping_is_minor():
    payload = {"transactions": [
        {"id": 1, "person": {"id": 592450}, "date": "2022-12-20", "typeCode": "SFA", "description": "New York Yankees signed free agent RF Aaron Judge."},
        {"id": 1, "person": {"id": 592450}, "date": "2022-12-20", "typeCode": "SFA", "description": "New York Yankees signed free agent RF Aaron Judge."},
        {"id": 2, "person": {"id": 660271}, "date": "2025-04-15", "typeCode": "NUM", "description": "TWP Shohei Ohtani changed number to 42."},
        {"id": 3, "person": {"id": 660271}, "date": "2022-07-18", "typeCode": "ASG", "description": "RHP Shohei Ohtani assigned to American League All-Stars."},
        {"id": 4, "person": {"id": 660271}, "date": "2018-06-08", "typeCode": "SC",
         "description": "Los Angeles Angels placed RHP Shohei Ohtani on the 10-day disabled list  retroactive to June 7, 2018."},
        {"id": 5, "date": "2018-06-08", "typeCode": "SC", "description": "No person."},
        {"id": 6, "person": {"id": 7}, "date": "2018-06-08", "typeCode": "TR"},
        {"id": 8, "person": {"id": 429719}, "date": "2010-07-30", "typeCode": "TR", "description": "Arizona traded RHP Edwin Jackson to Chicago for RHP Daniel Hudson."},
        {"id": 8, "person": {"id": 543339}, "date": "2010-07-30", "typeCode": "TR", "description": "Arizona traded RHP Edwin Jackson to Chicago for RHP Daniel Hudson."}]}
    found = L.parse_wire(payload)
    assert found[2:] == [[8, 429719, "2010-07-30", "TR", "Arizona traded RHP Edwin Jackson to Chicago for RHP Daniel Hudson."],
                         [8, 543339, "2010-07-30", "TR", "Arizona traded RHP Edwin Jackson to Chicago for RHP Daniel Hudson."]]   # one trade, both men
    assert found[:2] == [
        [1, 592450, "2022-12-20", "SFA", "New York Yankees signed free agent RF Aaron Judge."],
        [4, 660271, "2018-06-08", "SC", "Los Angeles Angels placed RHP Shohei Ohtani on the 10-day disabled list retroactive to June 7, 2018."]]
    assert L.wire_kind("TR", "x") == ("Trade", 0) and L.wire_kind("DFA", "x elected free agency.") == ("Free agent", 0)
    assert L.wire_kind("SC", "placed X on the 10-day injured list.") == ("Injured list", 1)
    assert L.wire_kind("SC", "activated X from the 60-day injured list.") == ("Activated", 1)
    assert L.wire_kind("SC", "placed X on the paternity list.") == ("Roster", 1)
    assert L.wire_kind("OPT", "x") == ("Optioned", 1) and L.wire_kind("XYZ", "x") == ("Xyz", 1)   # a code not seen before: shown, as minor


class _Session:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def get(self, url, headers=None, timeout=None):
        self.asked.append(url)
        body = self.answer(url)

        class Response:
            content = body if isinstance(body, bytes) else json.dumps(body).encode()

            def raise_for_status(self):
                pass
        return Response()


def test_a_month_of_the_wire_is_asked_for_until_it_has_settled(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "WIRE_FROM", 2026)
    session = _Session(lambda url: {"transactions": [{"id": 9, "person": {"id": 1}, "date": "2026-01-05", "typeCode": "TR", "description": "A trade."}]})
    assert L.fetch_wire(tmp_path, session, dt.date(2026, 3, 10), delay=0) == 3           # January to March
    assert "startDate=2026-01-01&endDate=2026-01-31&sportId=1" in session.asked[0] and "startDate=2026-03-01&endDate=2026-03-31" in session.asked[2]
    assert L._read_json(tmp_path / "wire" / "2026-01.json.gz") == {"fetched": "2026-03-10", "rows": [[9, 1, "2026-01-05", "TR", "A trade."]]}
    again = _Session(session.answer)
    assert L.fetch_wire(tmp_path, again, dt.date(2026, 3, 17), delay=0) == 2             # January settled on Feb 21; the others have not
    assert [url.split("startDate=")[1][:7] for url in again.asked] == ["2026-02", "2026-03"]


def test_draft_list_gives_the_round_the_pick_and_the_school(tmp_path, monkeypatch):
    payload = {"drafts": {"rounds": [{"picks": [
        {"pickRound": "1", "pickNumber": 32, "person": {"id": 592450}, "team": {"name": "New York Yankees"}, "school": {"name": "Fresno State"}},
        {"pickRound": "CB-A", "pickNumber": 36, "person": {"id": 2}, "team": {"name": "Miami Marlins"}},
        {"pickRound": "2", "pickNumber": 40, "team": {"name": "No Person"}}]}]}}
    assert L.parse_draft(payload, 2013) == [
        [592450, "2013-06-00", "Drafted by the New York Yankees in the 1st round (32nd overall) of the 2013 amateur draft, out of Fresno State."],
        [2, "2013-06-00", "Drafted by the Miami Marlins in round CB-A (36th overall) of the 2013 amateur draft."]]
    assert L.draft_month(2020) == "06" and L.draft_month(2021) == "07"
    monkeypatch.setattr(L, "WIRE_FROM", 2025)
    session = _Session(lambda url: payload)
    assert L.fetch_drafts(tmp_path, session, dt.date(2026, 5, 1), delay=0) == 1 and "/draft/2025?" in session.asked[0]   # 2026's is not held yet
    assert L.fetch_drafts(tmp_path, _Session(lambda url: payload), dt.date(2026, 5, 2), delay=0) == 0                    # a finished year: once


def _payroll(contracts):
    data = {"props": {"pageProps": {"dehydratedState": {"queries": [{"state": {"data": {"dataContract": contracts}}}]}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def test_payroll_page_gives_the_contract_and_the_seasons_from_this_one():
    years = [{"Season": 2025, "Salary": 40000000, "Type": "GUARANTEED"}, {"Season": 2026, "Salary": 40000000, "Type": "GUARANTEED"},
             {"Season": 2027, "Salary": 17000000, "Type": "CLUB OPTION"}, {"Season": 2028, "Salary": None, "Type": "ARB 2"},
             {"Season": 2029, "Salary": None, "Type": "FREE AGENT"}]
    found = L.parse_payroll(_payroll([
        {"contractSummary": {"playerId": "15640", "NoTradeNotes": "Full no-trade clause", "servicetime": "10.051"},
         "contractYears": years, "description": "9 yr, $360M (2023-31)"},
        {"contractSummary": {"playerId": "19755", "LongContractSummaryPayrollNote": "$68 million deferred annually"},
         "contractYears": [{"Season": 2027, "Salary": 16166666.66666667, "Type": "GUARANTEED"}, {"Season": 2028, "Salary": None, "Type": "FREE AGENT (NOT DISPLAYED)"}],
         "description": "10 yr, $700M (2024-33); Deferrals lower AAV"},
        {"contractSummary": {"playerId": "30000", "servicetime": "0.120"}, "description": "1 yr, TBD (2027)",
         "contractYears": [{"Season": 2027, "Salary": None, "Type": "PRE-ARB (TBD)"}, {"Season": 2028, "Salary": None, "Type": "ARB 1"}]},
        {"contractSummary": {"playerId": "sa3012345"}, "contractYears": years, "description": "a minor leaguer"}]), 2026)
    assert found == {15640: {"summary": "9 yr, $360M (2023-31)", "notes": ["Full no-trade clause", "Service time 10.051"],
                             "years": [[2026, 40000000, ""], [2027, 17000000, "Club option"], [2028, None, "Arb 2"]]},
                     19755: {"summary": "10 yr, $700M (2024-33); Deferrals lower AAV", "notes": ["$68 million deferred annually"], "years": [[2027, 16166667, ""]]},
                     30000: {"summary": "", "notes": [], "years": [[2027, None, "Pre-arb"], [2028, None, "Arb 1"]]}}   # club control, not a deal
    with pytest.raises(ValueError):
        L.parse_payroll("<html>blocked</html>", 2026)


def test_contracts_stay_when_a_club_page_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "CLUB_PAGES", ("yankees", "mets"))
    L._write_json(tmp_path / "deals.json.gz", {"fetched": "2026-11-28", "deals": {"15640": {"summary": "kept", "notes": [], "years": []}}})
    assert L.fetch_deals(tmp_path, _Session(lambda url: b"<html>blocked</html>"), dt.date(2026, 12, 5), delay=0) == {
        15640: {"summary": "kept", "notes": [], "years": []}}


def _war_files(folder, rows):
    folder.mkdir(parents=True, exist_ok=True)
    for name in L.BWAR_FILES:
        with gzip.open(folder / name, "wt", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["name_common", "mlb_ID", "player_ID", "year_ID", "team_ID", "stint_ID", "salary"])
            writer.writerows(rows)                               # the pitching file repeats the batting file's salary
    return folder


def test_salaries_come_from_the_war_files_once_each(tmp_path):
    con = sqlite3.connect(tmp_path / "baseball.sqlite")
    con.execute("CREATE TABLE players (pid INTEGER PRIMARY KEY, name TEXT, mlbam INT)")
    con.execute("CREATE TABLE rows (kind TEXT, season INT, i INT, pid INT, team TEXT)")
    con.executemany("INSERT INTO players VALUES (?, ?, ?)", [(1, "A", 101), (2, "B", 102), (3, "C", 103), (4, "No id", None)])
    con.executemany("INSERT INTO rows VALUES ('bat', ?, ?, ?, ?)", [
        (2024, 0, 1, "WSN"), (2024, 1, 2, "- - -"), (2024, 2, 3, "WSN"), (2025, 0, 1, "WSN"), (0, 0, 1, None)])
    bwar = _war_files(tmp_path / "bwar", [
        ["A", "101", "a01", "2024", "WSN", "1", "5000000"], ["A", "101", "a01", "2025", "WSN", "1", "NULL"],
        ["B", "102", "b01", "2024", "WSN", "1", "740000"], ["B", "102", "b01", "2024", "SDP", "2", "NULL"],
        ["C", "103", "c01", "2024", "WSN", "1", "1000000"], ["C", "103", "c01", "2024", "XXX", "2", "1000000"],
        ["C", "103", "c01", "2023", "XXX", "1", "600000.0"], ["D", "NULL", "d99", "2024", "WSN", "1", "9"], ["E", "999", "e01", "2024", "WSN", "1", "9"]])
    found = sorted(L.salaries(bwar, con), key=lambda row: (row[0], row[1], -row[3]))
    assert found == [(1, 2024, "WSN", 5000000), (2, 2024, "WSN", 740000),      # the site's own club code, by the vote of A
                     (3, 2023, None, 600000),                                  # a club code nobody votes for: no club shown
                     (3, 2024, "WSN", 1000000)]                                # the same figure under two clubs: once


def test_build_puts_the_sources_together(data_root, tmp_path, monkeypatch):
    out = tmp_path / "data"
    out.mkdir()
    (out / "baseball.sqlite").write_bytes((data_root / "baseball.sqlite").read_bytes())
    con = sqlite3.connect(out / "baseball.sqlite")
    judge, ohtani = (con.execute("SELECT mlbam FROM players WHERE pid = ?", (pid,)).fetchone()[0] for pid in (JUDGE, OHTANI))
    con.close()
    _war_files(out / "bwar", [["Aaron Judge", str(judge), "judgeaa01", "2024", "NYY", "1", "40000000"]])
    folder = out / L.FOLDER
    L._write_json(folder / "retrosheet.json.gz", {"rows": [[judge, None, "2009-06-09", "00000001", "Draft", "Drafted before the wire.", 0][:6],
                                                            [None, OHTANI, "2008-01-01", "0", "Signed", "Matched by FanGraphs id."],
                                                            [5, 6, "2008-01-01", "0", "Signed", "Nobody on the site."]]})
    L._write_json(folder / "draft" / "2013.json.gz", {"fetched": "2026-12-05", "rows": [[judge, "2013-06-00", "Drafted by the New York Yankees."]]})
    L._write_json(folder / "wire" / "2022-12.json.gz", {"fetched": "2026-12-05", "rows": [
        [7, judge, "2022-12-20", "SFA", "New York Yankees signed free agent RF Aaron Judge."],
        [8, judge, "2022-04-15", "NUM", "RF Aaron Judge changed number to 42."],
        [9, judge, "2023-06-06", "SC", "New York Yankees placed RF Aaron Judge on the 10-day injured list."]]})
    L._write_json(folder / "deals.json.gz", {"fetched": "2026-12-05", "deals": {
        str(JUDGE): {"summary": "9 yr, $360M (2023-31)", "notes": ["Full no-trade clause"], "years": [[2024, 40000000, ""], [2027, 40000000, ""], [2032, 20000000, "Club option"]]},
        "99999999": {"summary": "nobody", "notes": [], "years": []}}})
    report = L.build(out, today=dt.date(2026, 12, 5), fetching=False)
    assert {key: report[key] for key in ("salaries", "deals", "moves", "moved_players")} == {"salaries": 1, "deals": 1, "moves": 5, "moved_players": 2}
    monkeypatch.setattr(ledger, "where", lambda: out / L.FILE)
    found = ledger.of(JUDGE)
    assert [(move["day"], move["kind"], move["minor"]) for move in found["moves"]["rows"]] == [
        ("2009-06-09", "Draft", False), ("2013-06-00", "Draft", False), ("2022-12-20", "Signed", False), ("2023-06-06", "Injured list", True)]
    assert found["pay"]["total"] == "$40,000,000" and found["pay"]["rows"][0]["team"] == "NYY"
    assert [(year["label"], year["text"], year["what"]) for year in found["deal"]["years"]] == [
        ("2027", "$40,000,000", ""), ("2032", "$20,000,000", "Club option")]                 # 2024 is already in his salaries
    assert ledger.of(OHTANI)["moves"]["rows"][0]["text"] == "Matched by FanGraphs id." and ledger.of(424242) is None
    assert L.refresh(out) is None                                                # under a week old: left alone


@pytest.fixture
def ledgered(tmp_path, monkeypatch):
    """ledger.sqlite for the fixture's Judge, in a folder of its own."""
    path = tmp_path / ledgerdb.FILE
    ledgerdb.write(path, [(JUDGE, 2023, "NYY", 40000000), (JUDGE, 2024, "NYY", 40000000)],
                   {JUDGE: {"summary": "9 yr, $360M (2023-31)", "notes": ["Full no-trade clause"], "years": [[2024, 40000000, ""], [2025, 40000000, ""], [2031, 0, "Club option"]]}},
                   [(JUDGE, "2013-06-00", "0", "Draft", "Drafted by the New York Yankees in the 1st round (32nd overall) of the 2013 amateur draft.", 0),
                    (JUDGE, "2022-12-20", "1", "Signed", "New York Yankees signed free agent RF Aaron Judge.", 0),
                    (JUDGE, "2023-06-06", "1", "Injured list", "New York Yankees placed RF Aaron Judge on the 10-day injured list.", 1)], L.META)
    monkeypatch.setattr(ledger, "where", lambda: path)
    return path


def test_player_page_shows_his_salaries_his_contract_and_his_moves(client, ledgered):
    html = unescape(page(client, f"/player/{JUDGE}"))
    assert "/static/ledger.css?v=" in html
    salary = html.split('id="salary"')[1].split("</section>")[0]
    assert "<h2>Salary</h2>" in salary and "<b>$80.0M</b> over 2 seasons" in salary
    assert '<p class="ledger-deal"><b>Contract</b> 9 yr, $360M (2023-31)<span>Full no-trade clause</span></p>' in salary
    assert salary.count("<td>$40,000,000</td>") == 3 and 'href="/team/NYY?season=2024"' in salary       # two paid, one ahead; the site's team link
    assert '<tr class="ledger-ahead"><td class="t">2031</td><td class="t"><span class="chip">Club option</span></td><td></td>' in salary
    assert '<td class="t">Total</td><td class="t muted">2 seasons listed</td><td>$80,000,000</td>' in salary
    assert "Salaries: Baseball-Reference. Current contracts: FanGraphs RosterResource." in salary
    moves = html.split('id="transactions"')[1].split("</section>")[0]
    assert "Every move (3), with injured-list moves, options and recalls" in moves and moves.count("<li") == 3 and moves.count('<li class="minor">') == 1
    assert '<time datetime="2013-06">Jun 2013</time><span class="chip">Draft</span>' in moves
    assert "copyrighted by Retrosheet. Interested parties may contact Retrosheet at www.retrosheet.org." in moves
    assert 'id="salary"' not in page(client, f"/player/{OHTANI}")                 # nothing for him: no empty sections
    ledgered.unlink()                                                             # no file: the page is as before
    plain = page(client, f"/player/{JUDGE}")
    assert 'id="salary"' not in plain and 'id="transactions"' not in plain


def test_a_list_with_only_minor_moves_is_shown_whole(ledgered):
    ledgerdb.write(ledgered, [], {}, [(JUDGE, "2023-06-06", "1", "Injured list", "Placed on the injured list.", 1)], L.META)
    found = ledger.of(JUDGE)
    assert found["pay"] is None and found["deal"] is None and found["moves"]["shown"] == 0 and found["moves"]["hidden"] == 1
