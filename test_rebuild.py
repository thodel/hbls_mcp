"""Tests of the rebuild pipeline (rebuild/) and of the tools on a rebuilt database.

No model and no network: the OCR text is a hand-made excerpt of HBLS IV p. 500 (KISTLER), as qwen
writes it, and the structured family comes from the rule-based reader (members.py).
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from rebuild import build as build_mod
from rebuild import evaluate, members, segment, structure

PAGE_510 = """[HEADER] 500 KISTENPASS
[COL 1]
Altdorf (1895), sowie der Denkmäler für Alfred Escher. — *SKL*. — *NZZ* 1919, Nr. 1085. [H. Br.]
**KISTENPASS** (Kte. Glarus und Graubünden. S. *GLS*). Verbindung zwischen Brigels und Linthal. [Nz.]
**KISTLER.** Familien der Kte. Bern und Schwyz.
A. Kanton Bern. I. † Burgergeschlecht der Stadt Bern. Wappen: in Blau eine goldene Truhe. PETER, Mitglied der GC 1381. — BURKART, Herr zu Schönegg usw. (siehe v. Mülinen: *Beitr.* III, 43). — PETER, Bauherr 1426, Venner 1446. — _Peter_, Mitglied der GC 1440, des Kleinen Rats 1452, Landvogt zu Trachselwald 1452; † 1480. — *SBB* I. — *ADB*. — *LL*. — Von seinen Söhnen ist zu nennen: — PETER, Chorherr zu Amsoldingen, † 1492. In warscheinlichem Zusammenhange steht die heute noch blühende — II. Familie K. in Aarberg. Aus dieser stammte — HERMANN, * 1853, Pfarrer in Täuffelen, Staatsschreiber des Kts. Bern 1891-† 15. VI. 1916. — *Hst.* 36, Nr. 11. [H. Tr.]
B. Kanton Schwyz. Alteingesessenes Geschlecht der Gem. Reichenburg — FERDINAND, Dr. med. 1832-1914, Gemeindepräsident. — [R-r.] — PIUS, * 1877 in Reichenburg, Priester 1900, † 6. II. 1925 in Zizers. — [H. Br.]
**KITT.** Altes Geschlecht der Stadt Zürich. Wappen: in Blau eine Quittenbirne. — 1. SEBASTIAN, von Feld-
[COL 2]
KLARER
kirch (Vorarlberg), Seiler, Bürger 1535. — 2. DAVID, 1718-1802, Pfarrer in Seebach 1744. — 3. DAVID, 1776-1850, Kaufmann in Feldkirch. — *LL.* — *SKL.* [H. Br.]
**KLÆGER.** Siehe KLEGER.
**SKL.** Schweizerisches Künstler-Lexikon, kein Stichwort.
**KLANX.** Siehe CLANX."""


@pytest.fixture()
def pages_db(tmp_path):
    p = tmp_path / "pages.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    con.execute("INSERT INTO pages VALUES (4, 510, 'columns', 'ok', ?)", (PAGE_510,))
    con.commit()
    return con


def test_segment_cuts_headwords_and_joins_columns(pages_db):
    arts = segment.segment_volume(pages_db, 4, "columns")
    assert [a["headword"] for a in arts] == ["KISTENPASS", "KISTLER", "KITT", "KLÆGER", "KLANX"]
    kitt = arts[2]
    assert "SEBASTIAN, von Feldkirch (Vorarlberg)" in kitt["text"]   # hyphen joined over the column
    assert "KLARER" not in kitt["text"]                               # the running head is not text
    assert all(a["printed_page"] == 500 for a in arts)
    assert arts[3]["type"] == "verweis" and arts[3]["target"] == "KLEGER"
    assert arts[1]["type"] == "fam"
    assert any("bold-not-headword:SKL" in f for f in arts[3]["flags"])  # the stoplist kept SKL out


def test_members_of_kistler_and_kitt(pages_db):
    arts = {a["headword"]: a for a in segment.segment_volume(pages_db, 4, "columns")}
    k = members.find_members(arts["KISTLER"]["text"], "KISTLER")
    assert [m["name"] for m in k] == ["Peter", "Burkart", "Peter", "Peter", "Peter", "Hermann", "Ferdinand", "Pius"]
    assert (k[5]["birth"], k[5]["death"]) == (1853, 1916)
    assert (k[6]["birth"], k[6]["death"]) == (1832, 1914)
    assert (k[7]["birth"], k[7]["death"]) == (1877, 1925)
    assert k[3]["spaced"] and k[3]["death"] == 1480
    assert k[6]["branch"] == "B"
    t = members.find_members(arts["KITT"]["text"], "KITT")
    assert [(m["nr"], m["name"], m["birth"], m["death"]) for m in t] == [
        (1, "Sebastian", None, None), (2, "David", 1718, 1802), (3, "David", 1776, 1850)]
    assert not any(m["name"] in ("Skl", "Ll", "Adb") for m in k + t)   # literature is not a member


def test_rules_catch_a_bad_structure(pages_db):
    a = {x["headword"]: x for x in segment.segment_volume(pages_db, 4, "columns")}["KITT"]
    res = {"branches": [], "members": [
        {"nr": "1", "given": "Sebastian", "birth": None, "death": None, "kin": [], "anchor": "SEBASTIAN, von Feld"},
        {"nr": "3", "given": "David", "birth": 1850, "death": 1776, "kin": [{"relation": "son", "of_nr": "9", "of_name": None}],
         "anchor": "DAVID, 1776-1850, Kaufmann"}]}
    issues = structure.check(a, res)
    assert "numbering 1->3" in issues
    assert any(i.startswith("life span David") for i in issues)
    assert any(i.startswith("kin of_nr 9") for i in issues)
    assert any(i.startswith("rule-only member david nr 2") for i in issues)


def test_semiglobal_cer():
    assert evaluate.semiglobal("abc", "xxabcxx") == 0
    assert evaluate.semiglobal("abc", "xxabxx") == 1
    assert evaluate.norm_text("B e-\nrn  **X**  _Peter_") == evaluate.norm_text("B ern X Peter")
    assert evaluate.key("KLÆN") == evaluate.key("Klän") == "klaen"


@pytest.fixture()
def rebuilt(tmp_path, pages_db, monkeypatch):
    monkeypatch.setattr(structure, "ROOT", tmp_path)
    monkeypatch.setattr(build_mod, "struct_connect", lambda: structure.connect(tmp_path / "structure.db"))
    arts = segment.segment_volume(pages_db, 4, "columns")
    out = tmp_path / "hbls.staging.db"
    build_mod.build(arts, out, "test-1", None)
    import db as db_module
    db_module.set_db_path(str(out))
    return db_module


def test_family_members_and_ids_on_the_rebuilt_db(rebuilt):
    fam = rebuilt.get_family_members("KISTLER", 4)
    assert [m["given"] for m in fam][:3] == ["Peter", "Burkart", "Peter"]
    assert fam[0]["stable_id"] == "hbls-4-510-KISTLER#u1"
    kitt = rebuilt.get_family_members("kitt", 4)     # headword case does not matter
    assert [m["stable_id"] for m in kitt] == ["hbls-4-510-KITT#1", "hbls-4-510-KITT#2", "hbls-4-510-KITT#3"]
    m = rebuilt.get_member("hbls-4-510-KITT#3")
    assert m["given"] == "David" and m["birth_year"] == 1776 and "Kaufmann in Feldkirch" in m["passage"]
    assert "Seebach" not in m["passage"]               # the passage is this member's, not the one before


def test_search_persons_by_forename_and_family(rebuilt):
    hits = rebuilt.search_persons("Hermann Kistler")
    assert [(h["forename"], h["family_name"], h["birth_year"]) for h in hits] == [("Hermann", "KISTLER", 1853)]
    assert rebuilt.search_persons("Kistler, Pius")[0]["death_year"] == 1925
    assert len(rebuilt.search_persons("Kistler")) == 8   # one word: as before, forename or family


def test_corpus_stats_reports_the_data_version(rebuilt):
    s = rebuilt.db_stats()
    assert s["data_version"] == "test-1"
    assert s["counts"]["articles"] == 5
    cats = rebuilt.get_category_stats()
    assert cats["fam"] == 2 and cats["tem"] >= 2      # KLÆGER, KLANX are cross-references (type verweis)


def test_the_text_layer_db_says_what_it_is(tmp_path):
    import db as db_module
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.executescript(db_module.SCHEMA_SQL)
    con.close()
    db_module.set_db_path(str(p))
    assert db_module.db_stats()["data_version"] == "2025.07-textlayer"
    assert "error" in db_module.get_member("hbls-4-510-KISTLER#u1")


def test_gold_files_are_complete():
    files = sorted((evaluate.GOLD).glob("v*_p*.json"))
    listed = [tuple(map(int, ln.split())) for ln in (evaluate.HERE / "gold_pages.txt").read_text().splitlines()]
    have = {(json.loads(f.read_text())["volume"], json.loads(f.read_text())["pdf_page"]) for f in files}
    assert set(listed) <= have
    for f in files:
        g = json.loads(f.read_text())
        assert "cer_text" not in g, "the transcribed quarters stay out of the repository (rebuild/README.md)"
        assert g["cer_region"] in ("c1a", "c1b", "c2a", "c2b")
        for a in g["articles"]:
            assert a["type"] in ("fam", "bio", "geo", "tem", "verweis"), (f.name, a["headword"])


def test_a_bold_running_head_does_not_open_an_article(monkeypatch):
    monkeypatch.setattr(segment, "STOPLIST", {"SKL"})   # not the stoplist of whatever build lies on this machine
    # HBLS VI p. 330: the canton article SCHWYZ runs on; the OCR set the running heads in bold
    text = ("[HEADER] 320 SCHWYZ\n[COL 1]\n**SCHWYZ** (s. *GLS*). Einer der drei Urkantone, Ulrich Kätzli,\n"
            "[COL 2]\nWESEN)\n**SCHWYZ**\nwar alt Landammann.\n**SCHWYZER.** Familie.")
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    con.execute("INSERT INTO pages VALUES (6, 330, 'columns', 'ok', ?)", (text,))
    arts = segment.segment_volume(con, 6, "columns")
    assert [a["headword"] for a in arts] == ["SCHWYZ", "SCHWYZER"]
    assert "Kätzli, war alt Landammann." in arts[0]["text"]


def test_a_siglum_that_opens_an_article_stays_a_headword():
    from rebuild import abbrev
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    con.execute("INSERT INTO pages VALUES (1, 11, 'columns', 'ok', ?)",
                ("BIBLIOGRAPHISCHE ABKÜRZUNGEN\nSKL = Schweizerisches Künstler-Lexikon.\n"
                 "ZUG = Staatsarchiv Zug.\nURI = Staatsarchiv Uri.",))
    con.execute("INSERT INTO pages VALUES (7, 775, 'columns', 'ok', ?)",
                ("**ZUG** (franz. Zoug. S. *GLS*). Stadt und Kanton seit 1352.\n**SKL**\n",))
    found = abbrev.sigla(con)
    assert {"SKL", "ZUG", "URI"} <= found
    assert found & abbrev.body_headwords(con) == {"ZUG"}   # a bare bold SKL is no article


def test_front_matter_is_skipped_and_a_bold_title_with_a_stop_is_kept(monkeypatch):
    monkeypatch.setattr(segment, "STOPLIST", {"SKL"})
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    pages = {8: "[COL 1]\n**ZÜRICH:** Dr. phil. Edwin HAUSER, Adjunkt des Staatsarchivs. [E. H.]",
             12: "[HEADER] A\n[COL 1]\n**A.** Münzzeichen.",
             13: "[HEADER] 2 AARAU\n[COL 1]\n**AARAU.** Stadt.",
             14: "[HEADER] 3 AARBERG\n[COL 1]\n**KLOSTER.**\nI. Kte. Bern."}
    for p, t in pages.items():
        con.execute("INSERT INTO pages VALUES (1, ?, 'columns', 'ok', ?)", (p, t))
    arts = segment.segment_volume(con, 1, "columns")
    assert [a["headword"] for a in arts] == ["A", "AARAU", "KLOSTER"]   # no ZÜRICH from the contributors


def test_check_finds_invented_columns_and_suspect_pages():
    from rebuild import check
    real = "**KITT.** Altes Geschlecht der Stadt Zürich, Seiler, Bürger 1535, Pfarrer in Seebach. " * 30
    layer = check.norm(real.replace("Geschlecht", "Ge schlecht"))      # the text layer splits words
    invent = "**AARBURG,** Stadt im Kanton Luzern, an der Reuss, 430 m ü. M., mit einer Burg der Grafen."
    page = "[COL 1]\n" + real + "\n[COL 2]\n" + invent
    assert check.invented(page, layer) == {2}
    assert check.invented("[COL 1]\n" + invent, "") == {1}                # a plate: no text layer at all
    assert check.judge(4, 300, "[COL 1]\n" + real, layer)[0] is None
    assert check.judge(1, 86, "[COL 1]\n" + real[:600], layer)[0] == "suspect"     # most of the page missing
    kist = "[HEADER] 500 KISTENPASS\n[COL 1]\n**KISTLER.** Familien der Kte. Bern und Schwyz. " + real
    assert "prompt example or refusal in the text" in check.judge(1, 292, kist, layer)[1]
    assert check.judge(4, 510, kist, layer)[0] is None


def test_the_cutter_drops_invented_columns_and_runs_on(monkeypatch):
    from rebuild import check
    monkeypatch.setattr(segment, "STOPLIST", {"SKL"})
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    con.execute("CREATE TABLE layer (volume INTEGER, page INTEGER, text TEXT)")
    a = "**AARBERG.** Stadt im Kt. Bern, Sitz der Grafen von"
    b = "Aarberg und Neuenburg."
    pages = {40: ("[COL 1]\n" + a, a),
             41: ("[HEADER] 500 KISTENPASS\n[COL 1]\n**KISTLER.** Familien der Kte. Bern und Schwyz.", ""),
             42: ("[COL 1]\n" + b + "\n[COL 2]\n**AARBURG,** Stadt im Kanton Luzern, an der Reuss, 430 m.", b)}
    for p, (t, lay) in pages.items():
        con.execute("INSERT INTO pages VALUES (1, ?, 'columns', 'ok', ?)", (p, t))
        con.execute("INSERT INTO layer VALUES (1, ?, ?)", (p, check.norm(lay)))
    arts = segment.segment_volume(con, 1, "columns")
    assert [x["headword"] for x in arts] == ["AARBERG"]            # no KISTLER from the plate, no AARBURG
    assert arts[0]["text"].endswith("Sitz der Grafen von Aarberg und Neuenburg.")   # runs on across the plate


def test_namesakes_on_one_page_keep_their_own_members(tmp_path, monkeypatch):
    sdb = tmp_path / "structure.db"
    monkeypatch.setattr(build_mod, "struct_connect", lambda: structure.connect(sdb))
    mk = lambda t: {"volume": 1, "pdf_page": 95, "printed_page": 80, "column": 1, "headword": "ABT", "type": "fam",  # noqa: E731
                    "text": t, "flags": [], "target": None}
    one, two = mk("**ABT.** Familie der Stadt Bern."), mk("**ABT.** Familie der Stadt Zürich.")
    assert structure.article_id(one) == structure.article_id(two)
    con = structure.connect(sdb)
    for a, name in ((one, "Anna"), (two, "Zeno")):
        res = {"branches": [], "members": [{"nr": None, "given": name, "birth": None, "death": None, "branch": None,
                                            "offices": [], "kin": [], "anchor": ""}]}
        con.execute("INSERT INTO structure VALUES (?,?,?,?,?,?,?,?)",
                    (f"{structure.article_id(a)}@{structure.text_hash(a)}", structure.text_hash(a), "x", "ok",
                     json.dumps(res), None, 1, ""))
    con.commit()
    out = tmp_path / "o.db"
    build_mod.build([one, two], out, "t", None)
    rows = sqlite3.connect(out).execute("SELECT a.stable_id, m.given FROM articles a JOIN members m ON m.article_id=a.id "
                                        "ORDER BY a.id").fetchall()
    assert rows == [("hbls-1-95-ABT", "Anna"), ("hbls-1-95-ABT-2", "Zeno")]


def test_a_canton_is_no_family():
    a = {"type": "geo", "headword": "LUZERN", "text": "**LUZERN** (Stadt und Kanton. S. *GLS*). — 1. PETER, 1400-1450, "
         "Schultheiss. — 2. HANS, Schultheiss."}
    assert not structure.is_family(a)
    assert structure.is_family(dict(a, text=a["text"].replace("S. *GLS*", "Familie")))


def test_an_answer_cut_off_is_asked_again_in_halves(monkeypatch):
    def ask(client, prompt, attempt):
        text = prompt.split("Text:\n")[1]
        if len(text) > 2000:
            raise ValueError("finish_reason length")
        return {"branches": [], "members": [{"nr": None, "given": w} for w in text.split() if w.startswith("N")]}
    monkeypatch.setattr(structure, "ask", ask)
    text = " — ".join(f"N{i} Schultheiss und Landvogt zu Trachselwald" for i in range(120))
    res = structure.structure_article(None, {"headword": "REDING", "text": text})
    assert [m["given"] for m in res["members"]] == [f"N{i}" for i in range(120)]   # none lost, none twice


def test_loops_remarks_and_back_matter_open_no_articles(monkeypatch):
    monkeypatch.setattr(segment, "STOPLIST", set())
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    con.execute("INSERT INTO pages VALUES (7, 825, 'columns', 'ok', ?)",
                ("[COL 1]\n**ZYRO.** Familie der Stadt Thun.\n" + "**ZYRO.** (Fortsetzung.)\n" * 50
                 + "**ZZ.** Schluss. Aus.\n" * 9,))
    con.execute("INSERT INTO pages VALUES (7, 826, 'columns', 'ok', '[COL 1]\nSCHLUSSWORT der Redaktion')")
    arts = segment.segment_volume(con, 7, "columns")
    assert [a["headword"] for a in arts] == ["ZYRO", "ZZ"]
    assert arts[0]["text"] == "**ZYRO.** Familie der Stadt Thun." and "SCHLUSSWORT" not in arts[1]["text"]


def test_the_column_cut_follows_the_words():
    ocr = pytest.importorskip("rebuild.ocr")
    words = [(x, y, x + 35, y + 8) for y in range(60, 600, 10) for x in (40, 85, 130, 175, 260, 305, 350, 395)]
    g = ocr.word_gutter(words, 480)
    assert 210 <= g <= 260 and ocr.words_cut(words, g) == 0
    assert ocr.words_cut(words, 190) > 50                  # where the ink cut it
    assert ocr.word_gutter(words[:20], 480) is None         # a plate: no text layer to go by


def test_a_worse_reading_never_replaces_a_better_one():
    ocr = pytest.importorskip("rebuild.ocr")
    from rebuild import check
    con = sqlite3.connect(":memory:")
    con.executescript(ocr.SCHEMA)
    con.execute("CREATE TABLE layer (volume INTEGER, page INTEGER, text TEXT)")
    good = "Furrer Jonas von Winterthur, Ochsenbein Ulrich von Nidau, Druey Daniel Henri von Faoug."
    con.execute("INSERT INTO layer VALUES (2, 450, ?)", (check.norm(good),))
    con.execute("INSERT INTO pages(volume, page, mode, status, text) VALUES (2, 450, 'columns', 'pending', ?)", (good,))
    res = lambda t: {"status": "ok", "text": t, "finish": "stop", "seconds": 1, "pt": 1, "ct": 1}  # noqa: E731
    ocr.save(con, 2, 450, "columns", res("**BUNDESSTAAT.** (Fortsetzung.)"))
    assert con.execute("SELECT text, status, attempts FROM pages").fetchone() == (good, "ok", 1)
    ocr.save(con, 2, 450, "columns", res(good + " Munzinger."))
    assert con.execute("SELECT text FROM pages").fetchone()[0].endswith("Munzinger.")


def test_an_article_after_a_signature_on_the_same_line_is_cut():
    ln = "p. 41. [Fr. GISLER.] **SEEGRÆBEN** (Kt. Zürich). Polit. Gem. [X.] **nicht** fett."
    assert segment.split_openings(ln) == ["p. 41. [Fr. GISLER.]", "**SEEGRÆBEN** (Kt. Zürich). Polit. Gem. [X.] **nicht** fett."]


def test_member_ids_are_unique_when_branches_number_anew(tmp_path, monkeypatch):
    monkeypatch.setattr(build_mod, "struct_connect", lambda: structure.connect(tmp_path / "s.db"))
    a = {"volume": 4, "pdf_page": 68, "printed_page": 58, "column": 1, "headword": "HALLER", "type": "fam", "flags": [],
         "target": None, "text": "**HALLER.** Familien.\nA. Kanton Aargau. — 1. ULRICH, Kastlan. — 2. HANS, Vogt.\n"
                                 "B. Kanton Bern. — 1. JOHANNES, 1487-1531, Reformator."}
    build_mod.build([a], tmp_path / "o.db", "t", None)
    ids = [r[0] for r in sqlite3.connect(tmp_path / "o.db").execute("SELECT stable_id FROM members ORDER BY id")]
    assert ids == ["hbls-4-68-HALLER#1", "hbls-4-68-HALLER#2", "hbls-4-68-HALLER#1~2"]


def test_long_articles_come_in_parts_and_headwords_in_any_case(rebuilt, monkeypatch):
    monkeypatch.setattr(rebuilt, "ARTICLE_CHARS", 200)
    whole, off = "", 0
    while off is not None:
        a = rebuilt.get_article("kistler", 4, off)
        whole, off = whole + a["article_text"], a.get("next_offset")
    assert len(whole) == a["text_total"] > 600 and whole.startswith("KISTLER.")
    assert "next_offset" not in rebuilt.get_article("KLANX", 4) and "text_total" not in rebuilt.get_article("KLANX", 4)


def test_family_members_are_paged_and_carry_no_repeated_review(rebuilt):
    fam = rebuilt.get_family_members("KISTLER", 4)
    assert [m["stable_id"] for m in rebuilt.get_family_members("KISTLER", 4, 3, 3)] == [m["stable_id"] for m in fam[3:6]]
    assert all(m.get("review") in (None, True) for m in fam) and any(m.get("review") for m in fam)
    assert isinstance(rebuilt.get_member(fam[0]["stable_id"])["review"], list)


def test_names_with_umlauts_are_found(rebuilt):
    assert {h["family_name"] for h in rebuilt.search_persons("kistler")} == {"KISTLER"}
    assert rebuilt.fold("MÜLLER") == rebuilt.fold("Müller") and rebuilt.fold("KŒCHLIN") == rebuilt.fold("Köchlin")
    assert rebuilt.get_article("Kläger", 4)["headword"] == "KLÆGER"
    assert rebuilt.fold("KÖECHLIN") == rebuilt.fold("Koechlin") == rebuilt.fold("KŒCHLIN")
    assert rebuilt.search_persons("Hermann von Kistler")[0]["birth_year"] == 1853


def _volume(pages: dict[int, str], volume: int):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE pages (volume INTEGER, page INTEGER, mode TEXT, status TEXT, text TEXT)")
    for p, t in pages.items():
        con.execute("INSERT INTO pages VALUES (?, ?, 'columns', 'ok', ?)", (volume, p, t))
    return con


def test_a_new_letter_begins_below_both_columns(monkeypatch):
    monkeypatch.setattr(segment, "STOPLIST", set())
    con = _volume({332: "[COL 1]\n**VULLY.** Siehe WISTENLACH.\n**VULPI.** Bündner Familie, aus der\n"
                        "**WAADT** (s. *GLS*). Kanton. Der Ausdruck *Pagus*\n"
                        "[COL 2]\nmehrere Geistliche kamen. [L. J.]\n**VYU**, de. Genfer Familie. [H. G.]\nW\n"
                        "*Waldensis*, nämlich Waldgau.",
                   333: "[COL 1]\nDie Waadt kam an Bern."}, 7)
    a = segment.segment_volume(con, 7, "columns")
    assert [x["headword"] for x in a] == ["VULLY", "VULPI", "VYU, DE", "WAADT"]
    assert a[1]["text"].endswith("aus der mehrere Geistliche kamen. [L. J.]")
    assert a[2]["text"].endswith("[H. G.]") and a[3]["text"].endswith("*Pagus* *Waldensis*, nämlich Waldgau. Die Waadt kam an Bern.")


def test_ordinary_pages_keep_their_order():
    lines = [(1, "**VOGT.** A."), (1, "**VULLY.** B."), (2, "**WAADT.** C."), (2, "**WABERN.** D.")]
    assert segment.letter_change(lines) == lines      # the letter changes with the column


def test_checked_sub_headings_and_misread_headwords(monkeypatch, tmp_path):
    monkeypatch.setattr(segment, "STOPLIST", set())
    f = tmp_path / "c.tsv"
    f.write_text("# comment\nmerge\t2\t154\tDER ALTE ZÜRICHKRIEG\nrename\t2\t154\tOORDIER\tCORDIER\n")
    found = segment.corrections(f)
    monkeypatch.setattr(segment, "corrections", lambda: found)
    con = _volume({154: "[COL 1]\n**BERN.** Stadt.\n**DER ALTE ZÜRICHKRIEG.** Im Zwist.\n**OORDIER.** Pädagoge."}, 2)
    a = segment.segment_volume(con, 2, "columns")
    assert [x["headword"] for x in a] == ["BERN", "CORDIER"] and "Im Zwist" in a[0]["text"]
    assert a[1]["text"].startswith("**CORDIER.**")


def test_oe_read_as_ae_is_put_right_by_the_alphabet():
    arts = [{"headword": h, "text": f"**{h}.** X", "flags": []} for h in ("HÖGGER", "HÆNGG", "HÖRBST", "HUBER")]
    assert segment.fix_oe(arts, {1}) == 1 and arts[1]["headword"] == "HÖNGG" and arts[1]["text"] == "**HÖNGG.** X"


def test_a_rebuild_keeps_the_numeric_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(build_mod, "struct_connect", lambda: structure.connect(tmp_path / "s.db"))
    mk = lambda h: {"volume": 1, "pdf_page": 30, "printed_page": 20, "column": 1, "headword": h, "type": "tem",  # noqa: E731
                    "flags": [], "target": None, "text": f"**{h}.** Text."}
    build_mod.build([mk("A"), mk("B"), mk("C")], tmp_path / "1.db", "t", None)
    build_mod.build([mk("A"), mk("BB"), mk("C")], tmp_path / "2.db", "t", None, tmp_path / "1.db")
    assert sqlite3.connect(tmp_path / "2.db").execute("SELECT headword, id FROM articles ORDER BY id").fetchall() == [
        ("A", 1), ("C", 3), ("BB", 4)]


def test_the_corrections_file_is_well_formed():
    merge, rename, kind = segment.corrections()
    assert kind[(3, 259, "FREIBURG")] == "place" and kind[(8, 117, "MALEREI (DIE)")] == "topic"
    assert (2, 154, "DER ALTE ZÜRICHKRIEG") in merge and rename[(7, 490, "GARTNER")] == "WEINGARTNER"
    assert len(merge) > 100 and not merge & set(rename)


@pytest.mark.parametrize("headword, text, typ", [
    ("HILGARD", "**HILGARD.** KARL EMIL, aus Nordamerika, * 21. II. 1858 in Zürich, Bauingenieur.", "bio"),
    ("ALBERTI", "**ALBERTI,** GIOACHIMO, von Bormio, 1595-1673, Podestà.", "bio"),
    ("KONON", "**KONON** (CUNO, CONON), Bischof von Sitten, nahm 1179 teil.", "bio"),
    ("BASSUS", "**BASSUS.** Familie. Siehe **BASSO**.", "verweis"),
    ("APPENTEGGER, HANS", "**APPENTEGGER, HANS**. Siehe **ALLEMANN** (Bern) Nr. 2.", "verweis"),
    ("CLINDY", "**CLINDY** (Kt. Waadt, Bez. Yverdon). Vorstadt von Yverdon.", "geo"),
    ("BUWIX, VON", "**BUWIX**, von. Adeliges Ministerialengeschlecht des Klosters Pfäfers.", "fam"),
    ("SEVOGEL", "**SEVOGEL.** † vornehme Achtburgerfamilie der Stadt Basel. — HANS, 1400-1450, des Rats.", "fam"),
    ("THURGAUER ZEITUNG", "**THURGAUER ZEITUNG.** Tageszeitung, welche 1798-1803 als Wochenblatt erschien.", "tem"),
])
def test_article_types(headword, text, typ):
    assert segment.guess_type(headword, text)[0] == typ


def test_namesakes_are_listed_and_reached_by_stable_id(tmp_path, monkeypatch):
    import db as db_module
    monkeypatch.setattr(build_mod, "struct_connect", lambda: structure.connect(tmp_path / "s.db"))
    mk = lambda p, t: {"volume": 1, "pdf_page": p, "printed_page": p, "column": 1, "headword": "ABT", "type": "fam",  # noqa: E731
                       "flags": [], "target": None, "text": f"**ABT.** Familie der Stadt {t}."}
    build_mod.build([mk(95, "Bern"), mk(96, "Zug")], tmp_path / "n.db", "t", None)
    db_module.set_db_path(str(tmp_path / "n.db"))
    a = db_module.get_article("Abt", 1)
    assert "Bern" in a["article_text"] and [n["stable_id"] for n in a["namesakes"]] == ["hbls-1-96-ABT"]
    assert "Zug" in db_module.get_article("hbls-1-96-ABT", 1)["article_text"]
    assert db_module.get_article("hbls-1-97-ABT", 1) is None


def test_a_family_from_a_place_is_still_a_family():
    fam = {"type": "fam", "headword": "BIGLER", "text": "**BIGLER.** Familie aus Worb (Kt. Bern). — 1. CHRISTIAN, * 1802."}
    place = {"type": "geo", "headword": "BUTTENBERG", "text": "**BUTTENBERG** (Kt. Luzern, Amt Sursee). Twing."}
    assert structure.is_family(fam) and structure.is_place(place) and not structure.is_place(fam)


def test_a_column_without_bold_headwords_is_still_cut(monkeypatch):
    monkeypatch.setattr(segment, "STOPLIST", set())
    con = _volume({611: "[HEADER] 594 CLAPARÈDE\n[COL 1]\n**CLANX.** Ehemalige Burg, an die Ramsch-\n"
                        "[COL 2]\nCLAPARÈDE. Aus dem Languedoc stammende Familie. — 1. CLAUDE. [C. R.]\n"
                        "JEAN, sein Bruder, † 1750."}, 2)
    a = segment.segment_volume(con, 2, "columns")
    assert [x["headword"] for x in a] == ["CLANX", "CLAPARÈDE"] and "JEAN, sein Bruder" in a[1]["text"]


def test_a_single_plain_headword_between_bold_ones(monkeypatch):
    monkeypatch.setattr(segment, "STOPLIST", set())
    con = _volume({485: "[COL 1]\n**BUWIL** (Kt. Bern). Weiler. [L. J.]\nBUXTORF. Aus Camen eingewandert. [C. Ro.]\n"
                        "HANS, sein Sohn. [C. Ro.]\nJOHANN, † 1629.\n**BUZIO.** Maler."}, 2)
    assert [x["headword"] for x in segment.segment_volume(con, 2, "columns")] == ["BUWIL", "BUXTORF", "BUZIO"]


@pytest.mark.parametrize("headword, text, given", [
    ("DEDEKIND", "**DEDEKIND,** JULIUS WILHELM, * 1831 in Braunschweig, Dr. phil.", "Julius Wilhelm"),
    ("BAHNMAIER", "**BAHNMAIER**, Joh. Christoph, * 23. X. 1834 in Basel.", "Joh. Christoph"),
    ("HEIMONIUS", "**HEIMONIUS,** Abt von St. Maurice, wurde gegen 830 Bischof.", "Heimonius"),
    ("HILGARD", "**HILGARD.** KARL EMIL, aus Nordamerika, * 21. II. 1858.", "Karl Emil"),
])
def test_the_person_of_a_biography(headword, text, given):
    assert build_mod.bio_person({"headword": headword, "text": text})["given"] == given


def test_oe_written_twice():
    assert segment.clean_headword("KÖECHLIN.") == "KÖCHLIN" and segment.clean_headword("DŒERFLINGEN") == "DŒRFLINGEN"
    assert segment.clean_headword("POET, MICHAEL") == "POET, MICHAEL"
    assert segment.clean_headword("STÆEL") == "STÆEL"


def test_the_life_years_of_a_biography():
    p = build_mod.bio_person({"headword": "ALBERTI", "text": "**ALBERTI,** GIOACHIMO, von Bormio, 1595-1673, Podestà."})
    assert (p["given"], p["birth"], p["death"]) == ("Gioachimo", 1595, 1673)
    assert build_mod.bio_person({"headword": "ALBRECHT II", "text": "**ALBRECHT II.**, Herzog, * 1298, † 1358."})["given"] == "Albrecht II"


def test_hls_links_are_shown_where_the_database_has_them(rebuilt, tmp_path):
    import shutil
    db = rebuilt
    assert "hls" not in db.get_article("KISTLER", 4) and "hls_links" not in db.db_stats()   # no table: nothing
    assert "error" in db.find_by_hls("020070")
    path = tmp_path / "linked.db"
    shutil.copy(db._DB_PATH, path)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE article_links (hbls_id TEXT, hls_id TEXT, level TEXT, why TEXT, kind TEXT)")
    con.executemany("INSERT INTO article_links VALUES (?,?,?,?,?)", [
        ("hbls-4-510-KISTLER", "023797", "sicher", "Name gleich (Kistler), Kanton BE", "fam"),
        ("hbls-4-510-KISTLER#u6", "014335", "sicher", "Vorname gleich (Hermann)", "member")])
    con.execute("INSERT INTO meta VALUES ('hls_links', ?)", (json.dumps({"levels": ["sicher"], "data_version": "test-1"}),))
    con.commit()
    db.set_db_path(str(path))
    assert db.get_article("KISTLER", 4)["hls"][0]["url"] == "https://hls-dhs-dss.ch/de/articles/023797/"
    fam = db.get_family_members("KISTLER", 4)
    assert [m.get("hls", [{}])[0].get("hls_id") for m in fam if m.get("hls")] == ["014335"]
    assert db.search_persons("Hermann Kistler")[0]["hls"][0]["hls_id"] == "014335"
    m = db.get_member("hbls-4-510-KISTLER#u6")
    assert m["hls"][0]["hls_id"] == "014335" and m["article_hls"][0]["hls_id"] == "023797"
    back = db.find_by_hls("https://hls-dhs-dss.ch/de/articles/14335/")
    assert [x["stable_id"] for x in back["members"]] == ["hbls-4-510-KISTLER#u6"] and back["articles"] == []
    assert db.db_stats()["hls_links"]["links"] == 2
