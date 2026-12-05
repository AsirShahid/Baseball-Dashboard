"""pipeline/photos.py: Commons photos for players MLB has no headshot of. No network is used."""
from __future__ import annotations

import datetime as dt
import gzip
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import photos  # noqa: E402


def binding(item, pic, mlb=None, fg=None, br=None):
    row = {"item": {"value": f"http://www.wikidata.org/entity/{item}"},
           "pic": {"value": f"http://commons.wikimedia.org/wiki/Special:FilePath/{pic}"}}
    for key, value in (("mlb", mlb), ("fg", fg), ("br", br)):
        if value is not None:
            row[key] = {"value": value}
    return row


def info(name, w, h, mime="image/jpeg", artist="Keith Allison", license="CC BY-SA 2.0", desc=""):
    path = f"https://upload.wikimedia.org/wikipedia/commons/a/ab/{name}"
    # Asked at 250 px, the API gives a thumbnail address, or the original for a file no wider.
    thumb = (f"https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/{name}/250px-{name}" if w > 250
             else path) + "?utm_source=commons.wikimedia.org&utm_content=thumbnail"
    return {"url": path + "?utm_source=commons.wikimedia.org", "width": w, "height": h, "mime": mime,
            "thumburl": thumb,
            "page": f"https://commons.wikimedia.org/wiki/File:{name}", "artist": artist, "license": license,
            "license_url": "https://creativecommons.org/licenses/by-sa/2.0", "desc": desc}


def test_ids_are_read_the_way_wikidata_stores_them():
    assert photos.fangraphs_id("1384") == "1384"
    assert photos.fangraphs_id("10261&position=P") == "10261"
    assert photos.fangraphs_id("sa3001234") is None          # a minor-league id: not a site pid
    assert photos.file_title("http://commons.wikimedia.org/wiki/Special:FilePath/Matt%20Stairs%202011.jpg") \
        == "File:Matt Stairs 2011.jpg"
    items = photos.items_from_sparql([binding("Q3109345", "Matt%20Stairs.jpg", mlb="122644", fg="1384", br="s/stairma01")])
    assert items["Q3109345"] == {"mlb": {"122644"}, "fg": {"1384"}, "br": {"stairma01"}, "files": {"File:Matt Stairs.jpg"}}


def test_players_match_by_id_only_and_never_ambiguously():
    items = photos.items_from_sparql([
        binding("Q1", "A.jpg", mlb="100"),                  # by MLBAM id
        binding("Q2", "B.jpg", fg="2"),                     # by FanGraphs id (the pid)
        binding("Q3", "C.jpg", br="c/cccccc01"),            # by Baseball-Reference id, through the bWAR files
        binding("Q4", "D.jpg", mlb="400"), binding("Q5", "E.jpg", fg="4"),   # player 4: two items
        binding("Q6", "F.jpg", mlb="600"),                  # one item, two players (600 and pid 7)
        binding("Q6", "F.jpg", fg="7"),
    ])
    players = [(1, 100), (2, None), (3, 300), (4, 400), (6, 600), (7, None), (8, 800)]
    assert photos.match(players, items, {"300": {"cccccc01"}}) == {1: "Q1", 2: "Q2", 3: "Q3"}


def test_thumbnail_is_the_smallest_standard_width_that_fills_the_frame():
    # Portrait: 250 px wide is 308 tall, enough for 88x132 at 2x. No tracking query.
    assert photos.thumbnail(info("P.jpg", 1312, 1618)) == \
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/P.jpg/250px-P.jpg"
    # Landscape 3:2: cropped to 2:3 it needs 264 px of height, so 396 wide: 500.
    assert photos.thumbnail(info("L.jpg", 3000, 2000)).endswith("/500px-L.jpg")
    # A small file: never the original (Wikimedia rate-limits hotlinked originals), the
    # standard width just above its own, built the way Commons lays out thumbnails.
    assert photos.thumbnail(info("S.jpg", 200, 300)) == \
        "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/S.jpg/250px-S.jpg"
    assert photos.thumbnail(info("XS.png", 110, 160, mime="image/png")).endswith("/thumb/a/ab/XS.png/120px-XS.png")
    # A small TIFF or WebP thumbnail has another name: left out (none on Commons today).
    assert photos.thumbnail(info("S.tif", 200, 300, mime="image/tiff")) is None
    assert photos.thumbnail(info("T.tif", 2000, 3000, mime="image/tiff")).endswith("/250px-T.tif")
    assert photos.thumbnail(info("V.svg", 2000, 3000, mime="image/svg+xml")) is None
    assert photos.thumbnail(info("tiny.jpg", 60, 90)) is None


def test_pick_prefers_a_portrait_and_needs_a_license():
    wide, tall = info("wide.jpg", 3000, 2000), info("tall.jpg", 1000, 1500)
    assert photos.pick([wide, tall, None]) is tall
    assert photos.pick([dict(tall, license=""), wide]) is wide


def test_the_file_must_name_him_and_only_him():
    assert photos.names_him("Matt Stairs 2011.jpg", "Matt Stairs")
    assert photos.names_him("DelGainer.jpg", "Del Gainer")                      # run together
    assert photos.names_him("Cal Ripken Jr. in 1993.jpg", "Cal Ripken Jr.")    # suffix skipped
    assert photos.names_him("Roberto Pe\u00f1a 1969.jpg", "Roberto Pena")         # accents folded
    assert not photos.names_him("Cal Ripken Jr. in 1993.jpg", "Jeff Schneider")
    assert not photos.names_him("Red Grange 1925.jpg", "Red Badgro")
    assert not photos.names_him("1981 New York Mets 4x5 Photos.jpg", "Terry Leach")
    assert photos.several_people("Joe Cobb and Ty Cobb.jpeg") and photos.several_people("Sherry Smith+Otto Miller.jpg")
    assert photos.several_people("Randy Roth & Bryan Eversgerd.jpg")
    assert photos.several_people("1962 Yankees partial team photo with jack Cullen.jpg")
    assert not photos.several_people("J. T. Snow and Bronswell Patrick (cropped).jpg")   # cut to one of them
    assert not photos.several_people("Larry Cheney, head-and-shoulders portrait.jpg")
    assert not photos.several_people("1988 P&L - Brian Barnes (cropped).jpg")
    assert not photos.several_people("San Francisco Giants pitcher Alex Hinshaw warming up at AT&T Park.jpg")


def test_the_description_can_name_him():
    # Real Commons descriptions (2026-12-03).
    assert photos.described_as_him("Mike Magnante wearing glasses during his time with the Oakland Athletics",
                                   "Mike Magnante")
    assert photos.described_as_him("May 1961 Baseball Digest cover, showing Glen Hobbie", "Glen Hobbie")
    assert photos.described_as_him("Bain News Service,, publisher. Ernie Krueger , Cleveland AL, at Polo Grounds, "
                                   "NY (baseball)] [1913] 1 negative : glass ; 5 x 7 in.", "Ernie Krueger")
    assert photos.described_as_him("Professional baseball and basketball player Rick Herrscher", "Rick Herrscher")
    assert photos.described_as_him("Mike Mc Cormick, Brooklyn", "Mike McCormick")         # two words run together
    assert not photos.described_as_him("Scott hits in the bottom of the 8th", "Mel Ott")    # not inside a word
    assert not photos.described_as_him("British actress Edna Best (1900-1974)", "Lane Adams")
    assert not photos.described_as_him("", "Lane Adams")
    # Not about him alone: others named beside him, or he comes up only late in the text.
    assert not photos.described_as_him("Left to right: Geoff Geary, Pete LaForest and Rod Barajas of the "
                                       "Philadelphia Phillies in 2007", "Pete Laforest")
    assert not photos.described_as_him("The Penn Quakers football backfield in 1916: quarterback Bert Bell (left), "
                                       "halfback Ben Derr (center), and fullback Joe Berry .", "Joe Berry Jr.")
    assert not photos.described_as_him("Jason Shiell of the Atlanta Braves delivers a while Juan Castro of the "
                                       "Cincinnati Reds leads off first base", "Jason Shiell")
    assert not photos.described_as_him("Doug Henry (right) with the Omaha Storm Chasers", "Doug Henry")
    assert not photos.described_as_him("\"He's a young kid, and he needs some structure as far as his swing, but "
                                       "it's amazing to watch him hit balls,\" Chris Gwynn mentioned outfielders "
                                       "Chih-Hsien Chiang", "Chris Gwynn")
    assert not photos.described_as_him("Retired athletes, Bryan Hickerson of the San Francisco Giants; Keith Elias "
                                       "of the New York Giants; and Anthony Telford of the Texas Rangers", "Bryan Hickerson")


def test_a_cache_from_before_descriptions_is_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(photos.time, "sleep", lambda s: None)
    db = tmp_path / "baseball.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE players(pid INTEGER PRIMARY KEY, mlbam INT, last INT, name TEXT)")
    con.execute("INSERT INTO players VALUES (8, 800, 1967, 'Greg Goossen')")
    con.commit()
    con.close()
    old = info("Greg_Goosen.jpg", 1000, 1500)
    del old["desc"]
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "commons.json").write_text(json.dumps({"File:Greg Goosen.jpg": {"t": "2026-12-03", "info": old}}))
    (tmp_path / "photos" / "mlb.json").write_text(json.dumps({"800": {"s": 404, "t": "2026-12-03"}}))
    net = Network([binding("Q8", "Greg%20Goosen.jpg", mlb="800")] * 1200,
                  {800: 404}, {"File:Greg Goosen.jpg": info("Greg_Goosen.jpg", 1000, 1500, desc="Greg Goossen")})
    assert photos.fetch(tmp_path / "photos", db, None, session=net,
                        now=dt.datetime(2026, 12, 4, tzinfo=dt.timezone.utc))
    assert net.asked["commons"] == ["File:Greg Goosen.jpg"] and set(photos.load(tmp_path / "photos")) == {8}


def test_credit_is_plain_text():
    assert photos.credit('<a href="//commons.wikimedia.org/wiki/User:Djh57" class="new">Djh57</a>') == "Djh57"
    assert photos.credit("<bdi>Keith Allison</bdi> from Hanover, MD, USA") == "Keith Allison from Hanover, MD, USA"
    assert photos.credit("Bain News Service, publisher &amp; owner") == "Bain News Service, publisher & owner"
    assert photos.credit('<span class="unknown">Unknown author</span>Unknown author') == "Unknown author"
    assert photos.credit(None) == "Unknown author"


class Response:
    def __init__(self, status=200, body=None):
        self.status_code, self.ok, self.body = status, status < 400, body

    def json(self):
        return self.body

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


class Network:
    """Wikidata, MLB's image server and the Commons API, as photos.fetch uses them."""

    def __init__(self, sparql, mlb, files):
        self.sparql, self.mlb, self.files = sparql, mlb, files
        self.headers, self.asked = {}, {"mlb": [], "commons": []}
        self.limited = False             # Commons answers 429 (rate limited)

    def post(self, url, data=None, headers=None, timeout=None):
        if url == photos.SPARQL:
            return Response(body={"results": {"bindings": self.sparql}})
        if self.limited:
            return Response(429)
        titles = data["titles"].split("|")
        self.asked["commons"] += titles
        pages = []
        for t in titles:
            f = self.files.get(t)
            if f is None:
                pages.append({"title": t, "missing": True})
                continue
            pages.append({"title": t, "imageinfo": [{
                "url": f["url"], "thumburl": f["thumburl"], "width": f["width"], "height": f["height"],
                "mime": f["mime"], "descriptionurl": f["page"],
                "extmetadata": {"Artist": {"value": f"<bdi>{f['artist']}</bdi>"},
                                "LicenseShortName": {"value": f["license"]},
                                "LicenseUrl": {"value": f["license_url"]},
                                "ImageDescription": {"value": f"<p>{f['desc']}</p>"}}}]})
        return Response(body={"query": {"pages": pages}})

    def head(self, url, timeout=None, allow_redirects=True):
        mlbam = int(url.split("/people/")[1].split("/")[0])
        self.asked["mlb"].append(mlbam)
        return Response(self.mlb[mlbam])


def kept(root, *mlbams):
    """heads.json (pipeline/headshots.py) with an MLB headshot kept for these players."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "heads.json").write_text(json.dumps({"players": {
        str(m): {"s": 200, "t": "2026-12-03", "f": f"{m:016x}.png"} for m in mlbams}}))


def test_fetch_uses_commons_only_where_no_headshot_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(photos.time, "sleep", lambda s: None)
    db = tmp_path / "baseball.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE players(pid INTEGER PRIMARY KEY, mlbam INT, last INT, name TEXT)")
    con.executemany("INSERT INTO players VALUES (?,?,?,?)", [
        (1, 100, 2011, "Al One"), (2, 200, 2026, "Bo Two"), (3, 300, 1990, "Cy Three"),
        (4, 400, 1995, "Di Four"), (5, 500, 1996, "Ed Five"), (6, 600, 1980, "Fay Six"), (7, 700, 1980, "Gus Seven"),
        (8, 800, 1967, "Greg Goossen"), (9, 900, 1945, "Bert Shepard")])
    con.commit()
    con.close()
    bwar = tmp_path / "bwar"
    bwar.mkdir()
    with gzip.open(bwar / "war_daily_bat.txt.gz", "wt") as handle:
        handle.write("name_common,mlb_ID,player_ID\nC Player,300,cplayer01\n")
    sparql = [binding("Q1", "One.jpg", mlb="100"), binding("Q1", "One%20wide.jpg", mlb="100"),
              binding("Q1", "Game%20photo.jpg", mlb="100"),
              binding("Q2", "Two.jpg", fg="2"), binding("Q3", "Three.jpg", br="c/cplayer01"),
              binding("Q4", "Four%20Five.jpg", mlb="400"), binding("Q5", "Four%20Five.jpg", mlb="500"),
              binding("Q6", "Somebody%20Else.jpg", mlb="600"), binding("Q7", "Seven%20and%20Eight.jpg", mlb="700"),
              binding("Q8", "Greg%20Goosen.jpg", mlb="800"), binding("Q9", "Adam%20Jones%20baseball.jpg", mlb="900")]
    sparql *= 400       # Wikidata answers thousands of rows; fewer means something went wrong
    files = {"File:One.jpg": info("One.jpg", 1300, 1700), "File:One wide.jpg": info("One_wide.jpg", 3000, 2000),
             # Exactly 2:3 and described as him, but the file named for him wins.
             "File:Game photo.jpg": info("Game_photo.jpg", 1000, 1500, desc="Al One pitching in a 2009 game"),
             "File:Two.jpg": info("Two.jpg", 1000, 1500), "File:Three.jpg": info("Three.jpg", 1000, 1500),
             "File:Four Five.jpg": info("Four_Five.jpg", 1000, 1500),
             "File:Somebody Else.jpg": info("Somebody_Else.jpg", 1000, 1500),
             "File:Seven and Eight.jpg": info("Seven_and_Eight.jpg", 1000, 1500),
             "File:Greg Goosen.jpg": info("Greg_Goosen.jpg", 1000, 1500, desc="Greg Goossen, 1967 New York Mets"),
             "File:Adam Jones baseball.jpg": info("Adam_Jones_baseball.jpg", 1000, 1500,
                                                  desc="Baltimore Orioles player Adam Jones with a broken bat")}
    net = Network(sparql, {100: 404, 200: 200, 300: 404, 400: 404, 500: 404, 600: 404, 700: 404, 800: 404, 900: 404}, files)
    now = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc)
    kept(tmp_path / "photos", 200)
    assert photos.fetch(tmp_path / "photos", db, bwar, session=net, now=now)
    got = photos.load(tmp_path / "photos")
    # 1: no headshot kept, the portrait of his two files. 2: one is kept, so no Commons photo.
    # 3: matched through his Baseball-Reference id. 4 and 5: a photo two people link to.
    # 6: the file does not name him. 7: the file names two people. 8: the file name misspells
    # him but its description names him. 9: the file and its description are someone else.
    assert set(got) == {1, 3, 8}
    assert got[1] == {"url": "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/One.jpg/250px-One.jpg",
                      "page": "https://commons.wikimedia.org/wiki/File:One.jpg", "artist": "Keith Allison",
                      "license": "CC BY-SA 2.0", "license_url": "https://creativecommons.org/licenses/by-sa/2.0"}
    assert "File:Two.jpg" not in net.asked["commons"]
    # A week later nothing is asked again: Commons' details are kept, and MLB is never asked here.
    net.asked = {"mlb": [], "commons": []}
    assert not photos.fetch(tmp_path / "photos", db, bwar, session=net, now=now + dt.timedelta(days=7))
    assert net.asked == {"mlb": [], "commons": []}
    # A month later a headshot of player 1 is kept, so his Commons photo goes.
    kept(tmp_path / "photos", 100, 200)
    assert photos.fetch(tmp_path / "photos", db, bwar, session=net, now=now + dt.timedelta(days=30))
    assert net.asked == {"mlb": [], "commons": []}
    assert set(photos.load(tmp_path / "photos")) == {3, 8}
    counts = json.loads((tmp_path / "photos" / "photos.json").read_text())["counts"]
    assert counts == {"matched": 9, "mlb_missing": 7, "photos": 2}


def test_fetch_waits_for_a_database(tmp_path):
    assert photos.fetch(tmp_path / "photos", tmp_path / "missing.sqlite", session=object()) is False
    assert photos.load(tmp_path / "photos") == {} and photos.load(None) == {}


def test_a_rate_limited_run_keeps_what_came_and_the_next_one_finishes(tmp_path, monkeypatch):
    monkeypatch.setattr(photos.time, "sleep", lambda s: None)
    db = tmp_path / "baseball.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE players(pid INTEGER PRIMARY KEY, mlbam INT, last INT, name TEXT)")
    con.executemany("INSERT INTO players VALUES (?,?,?,?)", [(n, 1000 + n, 1990, f"Player P{n}") for n in range(1, 121)])
    con.commit()
    con.close()
    sparql = [binding(f"Q{n}", f"P{n}.jpg", mlb=str(1000 + n)) for n in range(1, 121)] * 10
    files = {f"File:P{n}.jpg": info(f"P{n}.jpg", 1000, 1500) for n in range(1, 121)}
    net = Network(sparql, {1000 + n: 404 for n in range(1, 121)}, files)
    calls = []
    real = photos.commons_info
    def second_call_limited(session, titles):
        calls.append(len(titles))
        net.limited = len(calls) == 2
        return real(session, titles)
    monkeypatch.setattr(photos, "commons_info", second_call_limited)
    now = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc)
    assert photos.fetch(tmp_path / "photos", db, None, session=net, now=now)
    assert len(photos.load(tmp_path / "photos")) == 50 and photos.pending(tmp_path / "photos") == 70
    assert photos.fetch(tmp_path / "photos", db, None, session=net, now=now)
    assert len(photos.load(tmp_path / "photos")) == 120 and photos.pending(tmp_path / "photos") == 0
    assert calls == [50, 50, 50, 20]      # the second run asks only for the 70 still missing
