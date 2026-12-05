"""Tests for rebuild/hls_links.py (HBLS ↔ HLS links). No network: the HLS answers are put into the cache and
the client runs offline.

    pytest test_hls_links.py
"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import db as server_db  # noqa: E402
from rebuild import hls_links as hl  # noqa: E402
from rebuild.build import EXTRA_SQL  # noqa: E402


# ── pure helpers ─────────────────────────────────────────────────────────────

def test_norm_umlaut_ocr_ligature_accents():
    assert hl.norm("STÆGER") == hl.norm("Stäger") == "staeger"
    assert hl.norm("Palézieux") == "palezieux"
    assert hl.norm("Müller") == hl.norm("MUELLER")


def test_hls_title_key():
    assert hl.hls_title_key("Erlach, von") == ("erlach", "")
    assert hl.hls_title_key("Eschenbach Kloster") == ("eschenbach", "Kloster")
    assert hl.hls_title_key("Lenzburg Herrschaft, Amt") == ("lenzburg", "Herrschaft")
    assert hl.hls_title_key("Meyer (LU)") == ("meyer", "")
    assert hl.hls_title_key("Meyer ZH, Rosen") == ("meyer", "")
    assert hl.hls_title_key("Bucher Familie, AG") == ("bucher", "")
    assert hl.hls_title_key("Saint-Maurice VD") == ("saintmaurice", "")
    assert hl.hls_title_key("Belfort GR, Burg") == ("belfort", "Burg")
    assert hl.title_qualifiers("Kyburg Grafschaft, Burg") == ["Grafschaft", "Burg"]
    assert hl.title_qualifiers("Altstätten") == hl.title_qualifiers("Burgdorf") == []


@pytest.mark.parametrize("hw, want", [
    ("ERLACH, von", (["ERLACH"], None)),
    ("GOESGEN (FREIE VON)", (["GOESGEN"], None)),
    ("TATTI, TATTO, de TATTIS", (["TATTI", "TATTO", "TATTIS"], None)),
    ("GÖSGEN (NIEDER-)", (["NIEDERGÖSGEN"], None)),           # GÖSGEN is another place
    ("HOF (Im)", (["Im HOF", "HOF"], None)),
    ("KISSLING, RICHARD", (["KISSLING"], "RICHARD")),
    ("RUE, RAYMOND de", (["RUE"], "RAYMOND")),
    ("* DETTLING", (["DETTLING"], None)),
])
def test_headword_parts(hw, want):
    assert hl.headword_parts(hw) == want


def test_person_parts_reads_the_forename_from_the_text():
    assert hl.person_parts("MEZ", "MEZ, ADAM, Orientalist, * 1869") == (["MEZ"], "ADAM")
    assert hl.person_parts("BRULART", "BRULART. — 1. Nicolas, Herr von Sillery") == (["BRULART"], "Nicolas")
    assert hl.person_parts("JENNER, von JENNER", "JENNER, von JENNER. Familien der Kte. Bern") == (["JENNER"], None)
    assert hl.person_parts("EPP, ÆPP, ÆPT", "EPP, ÆPP, ÆPT. Urner Geschlecht") == (["EPP", "ÆPP", "ÆPT"], None)
    assert hl.person_parts("KISTLER", "KISTLER. Familien der Kte. Bern") == (["KISTLER"], None)


def test_body_of_drops_the_headword_but_not_its_qualifier():
    assert hl.body_of("KISTLER", "KISTLER. Familien der Kte. Bern") == "Familien der Kte. Bern"
    assert hl.body_of("DETTLING", "* DETTLING. — Kanton Schwyz.") == "— Kanton Schwyz."
    assert hl.body_of("BIÈRE (HERREN VON)", "BIÈRE (HERREN VON). Dieses Geschlecht").startswith("(HERREN VON).")
    assert hl.body_of("SULZ, VON", "SULZ, von (auch blos SULTZER)").startswith("von (auch")


@pytest.mark.parametrize("hw, text, typ, want", [
    ("KISTLER", "KISTLER. Familien der Kte. Bern und Schwyz.", "fam", "fam"),
    ("SONVILIER", "SONVILIER (Kt. Bern, Amtsbez. Courtelary. S. GLS). Dorf.", "fam", "geo"),     # typed wrongly
    ("SAN JORIO", "SAN JORIO (JŒRISBERG) (Kt. Tessin, Bez. Bellinzona. S. GLS). Pass", "geo", "geo"),
    ("MIND, GOTTFRIED", "MIND, GOTTFRIED, Sohn eines Ungarn, *1768 in Worblaußen (Kt. Bern)", "tem", "bio"),
    ("DICEY, MARIE FRANÇOIS", "DICEY, MARIE FRANÇOIS, Baron, † 1641 in Regensburg.", "bio", "bio"),
    ("TRÄCHSLER (TRECHSLER)", "TRÄCHSLER (TRECHSLER). 1859 † Handwerkergeschlecht der Stadt Zürich", "geo", "fam"),
    ("LANDERSET, de", "LANDERSET, de (LANDRISET). Freiburgisches Patriziergeschlecht", "bio", "fam"),
    ("DORFMANN", "DORFMANN. Siehe COMANDER.", "verweis", "skip"),
    ("GERING und GERIG", "GERING und GERIG. Siehe GEERING.", "tem", "skip"),
    ("ROT", "ROT, de ROT. Familien verschiedener Kantone. Siehe ROTH.", "fam", "skip"),
    ("BÆRTISWIL", "BÆRTISWIL. Kt. Luzern. Siehe BERTISWIL.", "geo", "skip"),
    ("ANTIGORIO-TAL", "ANTIGORIO-TAL. Siehe OSSOLA (DOMO D').", "tem", "skip"),
    ("FÉ", "FÉ. Familie von St. George sur Loire, die seit 1644 in Genf", "fam", "fam"),
    ("MEZ", "MEZ, ADAM, Orientalist, * 1869 in Freiburg i. Br.", "tem", "bio"),                 # forename not bold
    ("EPP, ÆPP, ÆPT", "EPP, ÆPP, ÆPT. Urner Geschlecht in Altdorf", "fam", "fam"),             # spellings
    ("JENNER, von JENNER", "JENNER, von JENNER. Familien der Kte. Bern und Unterwalden.", "fam", "fam"),
    ("DOMMER, AUGUSTE", "DOMMER, AUGUSTE, * 1869, aus einer Familie von Bissingen", "fam", "bio"),
    ("ALPINISMUS", "ALPINISMUS. Unter Alpinismus verstehen wir die Bergreisen", "tem", "other"),
])
def test_kind_of(hw, text, typ, want):
    assert hl.kind_of(hw, text, typ) == want


@pytest.mark.parametrize("text, want", [
    ("(K t. Bern, Am tsbez. Erlach. S. GLS). Städtchen", {"BE"}),
    ("Familien der K te. Bern und Schwyz. A. Burgergeschlecht", {"BE", "SZ"}),
    ("Fam ilien der K te. G raubünden u. Tessin. A.", {"GR", "TI"}),
    ("von. Altangesehenes adeliges Berner Geschlecht", {"BE"}),
    ("f Geschlecht der S tadt Zürich, begründet durch", {"ZH"}),
    ("Eine der ältesten Fam ilien des K antons Uri, heute in Altdorf", {"UR"}),
    ("Fam ilie in Davos seit dem 15. Jahrh.", {"GR"}),
    ("Seit 1649 in Basel eingebürgertes Geschlecht", {"BS"}),
    ("Verbreitetes Geschlecht des K ts. Bern", {"BE"}),
    ("Fam ilie von Sauvigny im B ourbonnais", set()),
    ("f Bürgerliches Geschlecht der S tadt Bern seit 1643.", {"BE"}),
    ("von Einsiedeln. Wappen : geteilt von Blau und Rot", {"SZ"}),
    ("(Kt. Grau- bünden, Bez. Plessur)", {"GR"}),
    ("Burger- geschlecht der Stadt Bern und Familien der Kte. Zürich", {"BE", "ZH"}),
    ("(Kt. und Amtbez. Bern. S. GLS). Dorf", {"BE"}),
    ("(Kt., Bez. und Gem. Zürich. S. GLS)", {"ZH"}),
    ("Familien des Amtes Willisau seit dem 15. Jahrh.", {"LU"}),
    ("Unterwaldner Magistratengeschlecht", set()),
    ("Zürcher Magistratengeschlecht", {"ZH"}),
    ("Kt. Unterwalden", {"OW", "NW"}),
    ("Kt. Unterwalden nid dem Wald", {"NW"}),
    ("Kt. Appenzell", {"AR", "AI"}),
])
def test_cantons_in(text, want):
    assert hl.cantons_in(text) == want


def test_hls_cantons_and_span():
    art = {"place_class": ["Schweiz -> AG", "Schweiz -> BL", "Ausland -> Deutschland"],
           "time_span": ["1901–1950", "1401–1450"]}
    assert hl.hls_cantons(art) == {"AG", "BL"}
    assert hl.hls_span(art) == (1401, 1950)
    assert hl.hls_cantons({"place_class": ["Schweiz -> JU"]}) == {"BE"}  # the HBLS knows no canton Jura


@pytest.mark.parametrize("hw, text, want", [
    ("ERLACH", "(K t. Bern, Am tsbez. Erlach. S. GLS). Städtchen", "geo"),
    ("SIGGENTAL", "(K t. Aargau, Bez. Baden. S. GLS). Zwei Gem.", "geo"),
    ("KISTLER", "Familien der Kte. Bern und Schwyz.", "fam"),
    ("GRIESSENBERG", "von. Thurgauisches Freiherrengeschlecht", "fam"),
    ("TINGRY", "Pi er r e F r a n ç o i s , * 1743 in S o isso n s, f 6. II. 1821", "bio"),
    ("SZGL", "Schweizer Geschlechterbuch", "skip"),
    ("MŒRDERBURG", "", "skip"),
    ("GOTTESURTEIL", "( Ju di c i u mdei ). Proben, an deren Ausgang", "other"),
    ("AARBURG", "(VON). herren von Froburg, der Gründer von Schloss", "fam"),
    ("AARBERG", "( L A N D V O G T E I) . bezirk. Bis 1798 Landvogtei", "geo"),
    ("AARZIELE", "Siehe M. a r z il i", "skip"),
])
def test_article_kind(hw, text, want):
    assert hl.article_kind(hw, text) == want


def test_place_kind():
    assert hl.place_kind("( L A N D V O G T E I) . bezirk.") == "Landvogtei"
    assert hl.place_kind("(K t. Bern, Am tsbez. Erlach. S. GLS). Städtchen") == ""
    assert hl.place_kind("(Kt. Luzern). Kloster der Zisterzienserinnen") == "Kloster"
    assert hl.place_kind("(Kt. Luzern, Gem. Pfaffnau. S. GLS). Ehemalige Cisterzienser-Abtei, seit 1870") == "Kloster"
    assert hl.place_kind("(Kt. Graubünden, Gem. Klosters. S. GLS). Dorf in der Kirchgem. Klosters") == ""
    assert hl.place_kind("(Kt. und Bez. Schwyz. S. GLS). Gemeindeabteilung von Schwyz.") == ""
    assert hl.place_kind("(Kt. Schwyz). Ehemalige Burg, ursprünglicher Sitz") == "Burg"
    assert hl.QUAL_GROUP["Landvogtei"] == hl.QUAL_GROUP["Amtsbezirk"]


def test_lexical_qualifier():
    assert hl.lexical_qualifier(["Orte & Räume -> Religiös-kirchliche Einheiten -> Kloster, Abtei, Propstei"]) == "Kloster"
    assert hl.lexical_qualifier(["Orte & Räume -> Politische Einheiten -> Gemeinde"]) == ""
    assert hl.lexical_qualifier(None) == ""


# ── person matching ──────────────────────────────────────────────────────────

SCHINER = [
    {"id": "per-021302", "article_id": "021302", "family_name": "Schiner", "first_name": "Franz Joseph Ignaz",
     "birth_date": "1761-05-30", "death_date": "1845-02-27"},
    {"id": "per-021445", "article_id": "021445", "family_name": "Schiner", "first_name": "Hildebrand",
     "birth_date": "1754-10-01", "death_date": "1819-07-26"},
    {"id": "per-000001", "article_id": "000001", "family_name": "Schiner", "first_name": "Matthäus",
     "birth_date": "1465", "death_date": "1522-10-01"},
    {"id": "per-000002", "article_id": "000002", "family_name": "Schiner", "first_name": "Hans",
     "birth_date": "", "death_date": "1560"},
    {"id": "per-000003", "article_id": "000003", "family_name": "Schiner", "first_name": "Hans",
     "birth_date": "", "death_date": "1562"},
]


def test_person_levels():
    assert hl.match_person("Hildebrand", 1754, 1819, SCHINER)["level"] == "sicher"
    r = hl.match_person("Matthäus", None, 1522, SCHINER)
    assert (r["level"], r["hls_id"]) == ("wahrscheinlich", "000001")
    assert hl.match_person("Matthaeus", 1468, None, SCHINER)["level"] == "möglich"
    assert hl.match_person("Franz", 1761, 1845, SCHINER)["level"] == "sicher"  # first given name


def test_person_contradiction_and_missing_data():
    assert hl.match_person("Hildebrand", 1754, 1790, SCHINER)["level"] is None  # death 29 years off
    assert hl.match_person("Hildebrand", None, None, SCHINER)["level"] is None  # no dates: no guess
    assert hl.match_person("Peter", 1754, 1819, SCHINER)["level"] is None


def test_persons_by_family_name(tmp_path):
    rows = [{"article_id": "1", "family_name": "de La Harpe"}, {"article_id": "2", "family_name": "von der Weid"},
            {"article_id": "3", "family_name": "Erlacher"}, {"article_id": "4", "family_name": ""}]
    p = hl.Persons(_cache(tmp_path / "c.db", [("list_persons", {"limit": 500, "offset": 0}, rows)]))
    ids = lambda *n: [r["article_id"] for r in p.named(list(n))]  # noqa: E731
    assert ids("LAHARPE") == ids("LA HARPE") == ids("HARPE") == ["1"]
    assert ids("WEID") == ["2"] and ids("ERLACH") == [] and sorted(ids("WEID", "HARPE")) == ["1", "2"]


def test_better_only():
    r = hl.better_only([("a", {"level": "sicher", "hls_id": "1"}), ("b", {"level": "möglich", "hls_id": "1"}),
                        ("c", {"level": "möglich", "hls_id": "2"}), ("d", {"level": None})])
    assert [x["level"] for _, x in r] == ["sicher", None, "möglich", None]


def test_person_ambiguous_is_not_guessed():
    r = hl.match_person("Hans", None, 1561, SCHINER)
    assert r["level"] == "mehrdeutig" and sorted(r["candidates"]) == ["000002", "000003"]


# ── offline HLS client and full run ─────────────────────────────────────────

def test_parse_tool_result_sse_and_json():
    sse = ('event: message\r\ndata: {"jsonrpc":"2.0","id":1,"result":{"structuredContent":'
           '{"result":[{"id":"1"}]},"content":[]}}\r\n\r\n')
    assert hl.parse_tool_result(sse) == [{"id": "1"}]
    js = json.dumps({"jsonrpc": "2.0", "id": 1,
                     "result": {"content": [{"type": "text", "text": '{"id": "021009"}'}]}})
    assert hl.parse_tool_result(js) == {"id": "021009"}
    with pytest.raises(RuntimeError):
        hl.parse_tool_result(json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "x"}}))


def _cache(path, calls):
    hls = hl.HLS(path, offline=True)
    for tool, args, result in calls:
        hls.db.execute("INSERT INTO calls(tool, args, result) VALUES (?,?,?)",
                       (tool, json.dumps(args, sort_keys=True, ensure_ascii=False), json.dumps(result)))
    hls.db.commit()
    return hls


FAM = [{"id": "F1", "title": "Kistler", "category": "fam"},
       {"id": "F2", "title": "Meyer (LU)", "category": "fam"},
       {"id": "F3", "title": "Meyer (ZH)", "category": "fam"},
       {"id": "F4", "title": "Erlach, von", "category": "fam"},
       {"id": "F5", "title": "Gysin", "category": "fam"}]
GEO = [{"id": "G1", "title": "Erlach", "category": "geo"},
       {"id": "G2", "title": "Erlach Herrschaft", "category": "geo"},
       {"id": "G3", "title": "Erlach Amtsbezirk", "category": "geo"}]
ARTS = {"F1": ["SZ"], "F2": ["LU"], "F3": ["ZH"], "F4": ["BE"], "F5": ["BL", "BS"], "G1": ["BE"], "G2": ["BE"],
        "G3": ["BE"]}


@pytest.fixture
def setup(tmp_path):
    db = tmp_path / "hbls.db"
    c = sqlite3.connect(db)
    c.executescript(server_db.SCHEMA_SQL)  # the schema build.py writes
    for stmt in EXTRA_SQL.strip().split(";"):
        c.execute(stmt)
    c.executemany("INSERT INTO articles(id, stable_id, headword, type, article_text) VALUES (?,?,?,?,?)", [
        (1, "hbls-4-510-KISTLER", "KISTLER", "fam", "KISTLER. Familien der Kte. Bern und Schwyz. 1381 Peter."),
        (2, "hbls-5-1-MEYER", "MEYER", "fam", "MEYER. Familien des Kts. Luzern. 1500."),
        (3, "hbls-5-2-MEYER", "MEYER", "fam", "MEYER. Verbreitetes Geschlecht. 1600."),
        (4, "hbls-3-68-ERLACH", "ERLACH", "geo", "ERLACH (Kt. Bern, Amtsbez. Erlach. S. GLS). Städtchen, 1185."),
        (5, "hbls-3-68-ERLACH-2", "ERLACH, von", "fam", "ERLACH, von. Adeliges Berner Geschlecht. 1300."),
        (6, "hbls-4-1-GYSINN", "GYSINN", "fam", "GYSINN. Geschlecht des Kts. Basel-Landschaft. 1600."),
        (7, "hbls-6-1-KISTLERER", "KISTLERER", "verweis", "KISTLERER. Siehe KISTLER."),
        (8, "hbls-4-511-KISTLER", "KISTLER", "fam", "KISTLER. Familie des Kts. Bern. 1500."),
        (9, "hbls-5-3-MEYER", "MEYER", "fam", "MEYER. Name mehrerer Familien. 1600."),
        (10, "hbls-3-70-ERLACHHANS", "ERLACH, HANS", "bio", "ERLACH, HANS, * 1500, † 1560, Maler."),
        (14, "hbls-3-72-ERLACH", "ERLACH", "bio", "ERLACH (VON ERLACH), RUDOLF, * 1299, Ritter."),
        (15, "hbls-3-73-ERLACHHANS", "ERLACH, HANS", "bio", "ERLACH, HANS, Maler, aus einer Familie von Bern."),
        (11, "hbls-3-71-ERLACHPAUL", "ERLACH, PAUL", "tem", "ERLACH, PAUL, * 1700 in Bern, † 1760."),
    ])
    c.execute("INSERT INTO branches(article_id, label, canton) VALUES (9, 'A', 'Zürich')")
    c.executemany("INSERT INTO articles(id, stable_id, headword, type, article_text) VALUES (?,?,?,?,?)", [
        (12, "hbls-4-2-GYSIN", "GYSIN", "fam", "GYSIN. Familie von Liestal. 1600."),
        (13, "hbls-8-1-KISTLER", "KISTLER", "fam", "* KISTLER. — MAX, * 1884 in Wien, Lehrer."),
    ])
    c.executemany("INSERT INTO members(article_id, stable_id, given, birth_year, death_year, member_n) "
                  "VALUES (?,?,?,?,?,?)",
                  [(5, "hbls-3-68-ERLACH-2#1", "Rudolf", 1299, 1360, 1), (5, "hbls-3-68-ERLACH-2#2", "Hans", None, None, 2),
                   (5, "hbls-3-68-ERLACH-2#1~2", "Hans", 1500, 1560, 1),    # the second branch starts at 1 again
                   (5, "hbls-3-68-ERLACH-2#u1", "Paul", 1700, None, None),
                   (10, "hbls-3-70-ERLACHHANS#u1", "Hans", 1500, 1560, None)])
    c.executemany("INSERT INTO members(article_id, stable_id, given, birth_year, death_year, source) VALUES (?,?,?,?,?,?)",
                  [(14, "hbls-3-72-ERLACH#u1", "Rudolf", 1299, 1360, "bio"),
                   (15, "hbls-3-73-ERLACHHANS#u1", "Hans", 1500, 1560, "bio")])
    c.commit()
    calls = [("list_articles_by_category", {"category": "fam", "limit": 500, "offset": 0}, FAM),
             ("list_articles_by_category", {"category": "geo", "limit": 500, "offset": 0}, GEO),
             ("list_persons", {"limit": 500, "offset": 0},
              [{"id": f"per-{i}", "article_id": i, "family_name": f, "first_name": g, "birth_date": b, "death_date": d}
               for i, f, g, b, d in [("P1", "von Erlach", "Rudolf", "1299", "1360"),
                                     ("P2", "Erlacher", "Rudolf", "1299", "1360"),
                                     ("P3", "von Erlach", "Hans", "1500", "1560"),
                                     ("P4", "von Erlach", "Paul", "1700", "1760")]])]
    calls += [("get_article", {"article_id": k}, {"id": k, "place_class": [f"Schweiz -> {x}" for x in v],
                                                   "time_span": ["1251–1300", "1951–2000"]})
              for k, v in ARTS.items()]
    return db, _cache(tmp_path / "cache.db", calls), tmp_path / "out.db"


def test_run(setup):
    db, hls, out = setup
    stats = hl.run(str(db), str(out), hls, log=lambda m: None)
    o = sqlite3.connect(out)
    links = {r[0]: r[1:] for r in o.execute("SELECT hbls_id, hls_id, level, kind FROM article_links")}
    assert links["hbls-4-510-KISTLER"] == ("F1", "sicher", "fam")          # canton SZ agrees
    assert links["hbls-5-1-MEYER"] == ("F2", "sicher", "fam")              # LU picks one of two
    assert links["hbls-5-3-MEYER"] == ("F3", "sicher", "fam")              # ZH stands in its branch only
    assert "hbls-5-2-MEYER" not in links                                    # two Meyer, no canton: review
    assert links["hbls-3-68-ERLACH"] == ("G1", "sicher", "geo")             # the town, not the lordship
    assert links["hbls-4-2-GYSIN"][:2] == ("F5", "sicher")
    assert "hbls-4-1-GYSINN" not in links                                   # near spelling, but GYSIN has its own
    assert links["hbls-8-1-KISTLER"] == ("F1", "möglich", "fam")           # persons only, no canton
    assert not any("KISTLERER" in k for k in links)                         # a cross reference
    review = {r[0]: json.loads(r[1]) for r in o.execute("SELECT hbls_id, candidates FROM article_link_review")}
    assert sorted(review["hbls-5-2-MEYER"]) == ["F2", "F3"]
    assert "hbls-4-511-KISTLER" not in links and review["hbls-4-511-KISTLER"] == ["F1"]  # BE vs SZ: review
    assert stats["_types"]["skip"] == 1
    # the input DB is untouched
    assert sqlite3.connect(db).execute("SELECT name FROM sqlite_master WHERE name='article_links'").fetchone() is None


def test_near_spelling_is_moeglich(setup):
    db, hls, out = setup
    c = sqlite3.connect(db)
    c.execute("DELETE FROM articles WHERE headword = 'GYSIN'")
    c.commit()
    hl.run(str(db), str(out), hls, log=lambda m: None)
    assert sqlite3.connect(out).execute("SELECT hls_id, level FROM article_links WHERE hbls_id = 'hbls-4-1-GYSINN'"
                                        ).fetchall() == [("F5", "möglich")]


def test_run_takes_the_ids_of_the_database(setup):
    """Namesakes on one page (-2), repeated (~2) and missing (#u1) member numbers: the ids of the link table are
    those of the database, and no two items share one."""
    db, hls, out = setup
    hl.run(str(db), str(out), hls, log=lambda m: None)
    links = {r[0]: r[1:] for r in sqlite3.connect(out).execute("SELECT hbls_id, hls_id, level, kind FROM article_links")}
    assert links["hbls-3-68-ERLACH-2"] == ("F4", "sicher", "fam")
    assert links["hbls-3-68-ERLACH-2#1"] == ("P1", "sicher", "member")      # Erlacher is another family
    assert links["hbls-3-68-ERLACH-2#1~2"] == ("P3", "sicher", "member")
    assert links["hbls-3-68-ERLACH-2#u1"] == ("P4", "wahrscheinlich", "member")
    assert "hbls-3-68-ERLACH-2#2" not in links                               # no dates
    assert links["hbls-3-70-ERLACHHANS"] == ("P3", "sicher", "bio")         # the article, not its member row too
    assert "hbls-3-70-ERLACHHANS#u1" not in links
    assert links["hbls-3-72-ERLACH"] == ("P1", "sicher", "bio")             # forename and dates from its member row
    assert links["hbls-3-73-ERLACHHANS"] == ("P3", "sicher", "bio")         # «aus einer Familie»: still a person
    assert links["hbls-3-71-ERLACHPAUL"] == ("P4", "sicher", "bio")         # typed tem, dates from the text
    src = sqlite3.connect(db)
    known = {r[0] for t in ("articles", "members") for r in src.execute(f"SELECT stable_id FROM {t}")}
    assert set(links) <= known


def test_install_copies_one_level_and_checks_the_build(setup):
    db, hls, out = setup
    c = sqlite3.connect(db)
    c.execute("INSERT INTO meta VALUES ('data_version', 'test-1')")
    c.commit()
    hl.run(str(db), str(out), hls, log=lambda m: None)
    n = hl.install(str(out), str(db))
    t = sqlite3.connect(db)
    assert n == t.execute("SELECT count(*) FROM article_links").fetchone()[0] > 0
    assert {r[0] for r in t.execute("SELECT level FROM article_links")} == {"sicher"}
    assert json.loads(t.execute("SELECT value FROM meta WHERE key = 'hls_links'").fetchone()[0])["links"] == n
    assert hl.install(str(out), str(db)) == n                              # again: replaced, not doubled
    t.execute("UPDATE meta SET value = 'test-2' WHERE key = 'data_version'")
    t.commit()
    with pytest.raises(ValueError, match="test-1"):                        # links of another build
        hl.install(str(out), str(db))
    t.execute("UPDATE meta SET value = 'test-1' WHERE key = 'data_version'")
    t.execute("UPDATE articles SET stable_id = 'x' WHERE stable_id = 'hbls-4-510-KISTLER'")
    t.commit()
    with pytest.raises(ValueError, match="not in the target"):
        hl.install(str(out), str(db))


def test_offline_cache_miss_raises(tmp_path):
    hls = hl.HLS(tmp_path / "c.db", offline=True)
    with pytest.raises(LookupError):
        hls.call("get_article", article_id="000001")
