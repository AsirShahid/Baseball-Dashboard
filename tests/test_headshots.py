"""pipeline/headshots.py: headshots kept on this server. No network is used."""
from __future__ import annotations

import datetime as dt
import io
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import headshots  # noqa: E402


def png(color, size=(8, 12)) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGBA", size, color).save(out, "PNG")
    return out.getvalue()


PLACEHOLDER = png((20, 40, 120, 255))          # one image for every withheld player, as MLB's lockout plate


class Response:
    def __init__(self, status=200, body=b"", kind="image/png", data=None):
        self.status_code, self.content, self.headers, self._data = status, body, {"content-type": kind}, data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def json(self):
        return self._data


class Network:
    def __init__(self, mlb, espn, sfbb: str | None = "", wikidata=()):
        self.mlb, self.espn, self.sfbb, self.wikidata = mlb, espn, sfbb, list(wikidata)
        self.headers = {}
        self.asked = {"mlb": [], "espn": []}

    def get(self, url, timeout=None):
        if url == headshots.SFBB_MAP:
            return Response(200 if self.sfbb is not None else 500, (self.sfbb or "").encode(), "text/csv")
        if "mlbstatic" in url:
            m = int(url.split("/people/")[1].split("/")[0])
            self.asked["mlb"].append(m)
            status, body = self.mlb.get(m, (404, b""))
            return Response(status, body)
        e = url.split("/full/")[1].split(".png")[0]
        self.asked["espn"].append(e)
        status, body = self.espn.get(e, (404, b""))
        return Response(status, body)

    def post(self, url, data=None, headers=None, timeout=None):
        assert url == headshots.SPARQL
        return Response(200, b"", "application/json", {"results": {"bindings": [
            {"mlb": {"value": m}, "espn": {"value": e}} for m, e in self.wikidata]}})


def database(path: Path, players):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE players(pid INTEGER PRIMARY KEY, mlbam INT, last INT)")
    con.executemany("INSERT INTO players VALUES (?,?,?)", [(i, m, last) for i, (m, last) in enumerate(players, 1)])
    con.commit()
    con.close()


def test_espn_ids_are_matched_by_id_and_never_ambiguously():
    sfbb = "IDPLAYER,MLBID,ESPNID\na,1,11\nb,2,22\nc,3,33\nd,5,55\ne,6,55\nf,7,\ng,N/A,77\n"
    net = Network({}, {}, sfbb, [("1", "11"), ("2", "23"), ("4", "44")])
    # 1: both agree. 2: they disagree. 3 and 4: one source each. 5 and 6: one ESPN id for two players.
    assert headshots.espn_ids(net) == {1: "11", 3: "33", 4: "44"}
    net.sfbb = None                               # the id map is down: Wikidata alone
    assert headshots.espn_ids(net) == {1: "11", 2: "23", 4: "44"}


def test_kept_photos_placeholders_and_espn(tmp_path, monkeypatch):
    monkeypatch.setattr(headshots.time, "sleep", lambda s: None)
    db = tmp_path / "baseball.sqlite"
    # 1001-1004 played in the latest season (2026); 1005 retired in 1990; 1006 in 2015.
    database(db, [(1001, 2026), (1002, 2026), (1003, 2026), (1004, 2026), (1005, 1990), (1006, 2015)])
    a, b, espn2 = png((200, 0, 0, 255)), png((0, 200, 0, 255)), png((0, 0, 200, 255), (176, 264))
    net = Network({1001: (200, a), 1002: (200, PLACEHOLDER), 1003: (200, PLACEHOLDER), 1004: (200, PLACEHOLDER),
                   1006: (200, b)}, {"e2": (200, espn2)})
    mapping = {1002: "e2", 1004: "e4"}            # 1003: no ESPN id; 1004: ESPN has no photo
    root = tmp_path / "photos"
    day = dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc)
    assert headshots.fetch(root, db, session=net, now=day, workers=2, espn_map=mapping)
    got = headshots.chosen(root)
    assert {m: s for m, (s, _) in got.items()} == {1001: "MLB", 1002: "ESPN", 1006: "MLB"}
    assert (root / "heads" / got[1001][1]).read_bytes() == a and got[1002][1].endswith(".webp")
    # The placeholder is no one's photo and is not kept on disk; it is remembered.
    state = json.loads((root / "heads.json").read_text())
    plate = headshots.keep(tmp_path, PLACEHOLDER, "png").split(".")[0]
    assert state["placeholders"] == [plate] and not list((root / "heads").glob(plate + ".*"))
    assert sorted(p.name for p in (root / "heads").iterdir()) == sorted(n for _, n in got.values())
    assert state["players"]["1005"]["s"] == 404 and state["players"]["1002"]["s"] == "p"
    assert sorted(net.asked["espn"]) == ["e2", "e4"]      # only for players MLB withholds, by id

    # Three days later nothing is due.
    net.asked = {"mlb": [], "espn": []}
    assert not headshots.fetch(root, db, session=net, now=day + dt.timedelta(days=3), workers=2, espn_map=mapping)
    assert net.asked == {"mlb": [], "espn": []}

    # A week later the withheld players are asked again; MLB still withholds them; ESPN is not due.
    assert not headshots.fetch(root, db, session=net, now=day + dt.timedelta(days=8), workers=2, espn_map=mapping)
    assert sorted(net.asked["mlb"]) == [1002, 1003, 1004] and net.asked["espn"] == []

    # 1001's kept photo survives MLB withholding him later, and a failed answer (1002) changes nothing.
    net.mlb = {1001: (200, PLACEHOLDER), 1002: (500, b""), 1003: (200, PLACEHOLDER), 1004: (200, PLACEHOLDER)}
    net.asked = {"mlb": [], "espn": []}
    headshots.fetch(root, db, session=net, now=day + dt.timedelta(days=30), workers=2, espn_map=mapping)
    assert 1001 in net.asked["mlb"] and headshots.chosen(root)[1001] == got[1001]
    assert headshots.chosen(root)[1002] == got[1002]

    # The lockout ends: MLB's own photo beats ESPN's.
    c = png((90, 90, 0, 255))
    net.mlb = {1002: (200, c), 1003: (200, PLACEHOLDER), 1004: (200, PLACEHOLDER)}
    assert headshots.fetch(root, db, session=net, now=day + dt.timedelta(days=40), workers=2, espn_map=mapping)
    assert headshots.chosen(root)[1002][0] == "MLB"
    assert (root / "heads" / headshots.chosen(root)[1002][1]).read_bytes() == c


def test_a_missing_database_asks_nothing(tmp_path):
    assert headshots.fetch(tmp_path / "photos", tmp_path / "missing.sqlite", session=object()) is False
    assert headshots.chosen(tmp_path / "photos") == {} and headshots.chosen(None) == {}
