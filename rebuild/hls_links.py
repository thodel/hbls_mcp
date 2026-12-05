"""HBLS ↔ HLS: link HBLS articles (families, places, persons) and family members to HLS articles.

Step 4 of the HBLS rebuild plan. Reads a rebuilt HBLS database (rebuild/build.py: `articles`, `members`,
`branches`; read-only) and writes the links into a separate output database:

    article_links(hbls_id, hls_id, level, why, kind, article_id, member_n)
    article_link_review(hbls_id, kind, article_id, member_n, why, candidates)   -- ambiguous, not guessed

`hbls_id` is the `stable_id` of the HBLS database, read from its columns and never composed here: an article
`hbls-4-510-KISTLER` (a namesake on the same page `…-2`), a member `…#3` (a repeated number `#3~2`, no number
`#u1`). `article_id` is the row id in the input DB, kept for convenience (it is not stable across rebuilds).
A person article is linked as `bio` with the id of the article; the member row it carries for the same person
(`#u1`) gets no second link.

HLS candidates come from the HLS MCP server, throttled and cached (sqlite, one row per call):
  - families and places: the title catalogue (`list_articles_by_category` fam/geo, fetched once),
    cantons and time span of a candidate from `get_article` (place_class "Schweiz -> BE", time_span);
  - persons: the whole person list (`list_persons`, about 50 calls), grouped by family name here. One search per
    surname, as before, was cut at 200 rows and lost persons called Meyer or Müller.

Levels (one HLS article per HBLS item). Not linked but listed in article_link_review: several candidates that
fit equally well (mehrdeutig), and an exact name whose canton differs (prüfen).
  sicher         family/place: exact name, canton agrees (unique among the candidates)
                 person: given name agrees and birth AND death year agree (±1)
  wahrscheinlich family/place: exact name, single candidate, canton not checkable on one side
                 person: given name agrees and one life year agrees (±1), none contradicts
  möglich        family/place: a near-identical spelling with agreeing canton
                 person: given name agrees and a life year lies within ±5 years, none contradicts
A family whose HBLS years do not overlap the HLS time span drops one level.

    python -m rebuild.hls_links --db hbls.db --out hls_links.db [--cache hls_cache.db] [--kinds fam,geo,bio,member]
    python -m rebuild.hls_links install hls_links.db hbls.db [--levels sicher]   # into the served database

The HLS endpoint is $HLS_MCP_URL (default https://tei.dh.unibe.ch/mcp/hls/mcp; on tei
http://127.0.0.1:8004/mcp/hls/mcp). Public access needs $HLS_MCP_AUTH, the full Authorization header value.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from .members import years as life_years

DEFAULT_URL = "https://tei.dh.unibe.ch/mcp/hls/mcp"
LEVELS = ("sicher", "wahrscheinlich", "möglich")

# ── Normalising ──────────────────────────────────────────────────────────────

# OCR of the HBLS headwords writes Ä/Ö as Æ/Œ (STÆGER, MŒRDERBURG)
_OCR_LIGATURES = str.maketrans({"Æ": "Ä", "æ": "ä", "Œ": "Ö", "œ": "ö"})
_UMLAUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_PARTICLE = re.compile(r"^(von der|von|vom|de|di|da|du|des|della|zum|zur|zu)\s+", re.IGNORECASE)
# words that are no name of their own: «ERLACH, von», «THANNA, de la», «HOF (Im)»
PARTICLES = {"von", "vom", "der", "dem", "den", "de", "la", "le", "les", "di", "da", "du", "des", "del", "della",
             "d", "zum", "zur", "zu", "im", "in", "am", "ab", "auf", "ob", "an", "und", "van", "ze", "die", "das", "il",
             "l", "freie", "herren", "grafen", "edle", "ritter", "freiherren"}


def norm(s: str | None) -> str:
    """Compare form of a name: lower case, ä→ae (HBLS spells both), accents dropped, only letters."""
    s = (s or "").translate(_OCR_LIGATURES).lower().translate(_UMLAUT)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z]", "", s)


def words(s: str) -> list[str]:
    return [w for w in re.split(r"[\s'’]+", s.strip()) if w]


def is_particle(s: str) -> bool:
    return all(w.lower().strip(".") in PARTICLES for w in words(s))


def strip_particles(s: str) -> str:
    """«RAYMOND de» → RAYMOND, «de TATTIS» → TATTIS."""
    ws = words(s)
    while ws and ws[0].lower() in PARTICLES:
        ws.pop(0)
    while ws and ws[-1].lower() in PARTICLES:
        ws.pop()
    return " ".join(ws)


_PREFIX = re.compile(r"(ALT|NEU|OBER|UNTER|NIEDER|MITTEL|HINTER|VORDER|GROSS|KLEIN)-?", re.IGNORECASE)
_LEAD = {"im", "am", "zum", "zur", "in der", "auf der", "an der", "ab", "la", "le", "les"}


def headword_parts(headword: str) -> tuple[list[str], str | None]:
    """(names, given name) of a headword of the rebuild. The first name is the one to look for, the others are
    spellings to try after it:
      «ERLACH, von» → [ERLACH]; «GOESGEN (FREIE VON)» → [GOESGEN]; «TATTI, TATTO, de TATTIS» → three spellings;
      «GÖSGEN (NIEDER-)» → [NIEDERGÖSGEN] only, GÖSGEN is another place; «HOF (Im)» → [Im HOF, HOF];
      «KISSLING, RICHARD» → [KISSLING], RICHARD."""
    s = (headword or "").replace("’", "'").strip().lstrip("*").strip()
    parens = [p.strip() for p in re.findall(r"\(([^)]*)\)?", s)]
    s = re.sub(r"\([^)]*\)?", "", s).strip()
    pieces = [x.strip() for x in re.split(r"\s*,\s*|\s+(?:oder|od\.)\s+", s)]
    names, given = [pieces[0]], None
    for piece in pieces[1:] + parens:
        if not piece or piece.lower() in _LEAD:
            if piece:
                names.insert(0, f"{piece} {pieces[0]}")
            continue
        if _PREFIX.fullmatch(piece):
            names = [piece.rstrip("-") + pieces[0]]
            continue
        name = strip_particles(piece)
        a, b = norm(pieces[0]), norm(name)
        if not b or re.search(r"\d", name):
            continue
        if a != b and (a[:3] == b[:3] or difflib.SequenceMatcher(None, a, b).ratio() >= 0.7):
            names.append(name)  # another spelling
        elif piece not in parens and given is None:
            given = name
    return names, given


_GIVEN_IN_TEXT = re.compile(r"^[,.]\s*(?:—\s*)?(?:1\.\s*)?((?:[A-ZÄÖÜÆŒÉÈÎ][\w'’-]+\.?\s?){1,4})(?:(?:de|von|di|du)\s?)?,")


def person_parts(headword: str, text: str | None, typ: str | None = None) -> tuple[list[str], str | None]:
    """headword_parts, corrected by the text: «MEZ» with the text «MEZ, ADAM, Orientalist» is a person, the OCR
    set only the family name in bold; «EPP, ÆPP, ÆPT. Urner Geschlecht» has spellings, not a forename."""
    names, given = headword_parts(headword)
    rest = after_name(headword, text or "")
    # a person typed `bio` stays one: «BOUDON, DAVID. Genferischer Graveur, aus einer … Familie»
    if given and typ != "bio" and not rest.lstrip().startswith(",") and _FAM.search(squeeze(rest, 120)):
        return names + ([given] if norm(given) != norm(names[0]) else []), None
    if not given and len(names) == 1 and not re.search(r"[(,]", headword):
        m = _GIVEN_IN_TEXT.match(rest)
        if m and not _FAM.search(squeeze(m.group(1))):
            given = m.group(1).strip()
    return names, given


def after_name(headword: str, text: str) -> str:
    """The text of an article after its whole headword («NAME, VORNAME»), where the life dates stand."""
    t = re.sub(r"^\s*\*\s+", "", text or "")
    hw = headword.strip().lstrip("* ")
    return t[len(hw):] if t[:len(hw)].upper() == hw.upper() else t


def body_of(headword: str, text: str | None) -> str:
    """The article text without its name: the rebuild stores «KISTLER. Familien der Kte. …», the patterns here
    read what follows. A qualifier stays: «(HERREN VON). …», «von. …»."""
    t = re.sub(r"^\s*\*\s+", "", text or "")
    name = re.split(r"\s*[,(]", headword.strip().lstrip("* "))[0]
    if name and t[:len(name)].upper() == name.upper():
        t = t[len(name):]
    return re.sub(r"^[\s,.]+", "", t)


def squeeze(text: str | None, n: int | None = None) -> str:
    """Lower-case text without any whitespace and line-end hyphens: makes letter-spaced type («K an ton B ern»)
    and broken words («Burger- geschlecht») searchable."""
    t = re.sub(r"\xad\s*|(?<=[a-zäöü])-\s+(?=[a-zäöü])(?!und\b|u\.|oder\b)", "", text or "")
    if n is not None:
        t = t[:n]
    return re.sub(r"\s+", "", t).lower()


# HLS titles carry a qualifier ("Eschenbach Kloster", "Lenzburg Herrschaft, Amt", "Belfort GR, Burg")
_QUAL_WORDS = ("Gemeinde|Herrschaft|Amtsbezirk|Bezirk|Amt|Landvogtei|Vogtei|Kloster|Stift|Burg|Schloss|Pfarrei|Kanton|"
               "Grafschaft|Freiherrschaft|Gericht|Dorf|Weiler|Region|Tal|Kommende|Priorat|Propstei|Abtei|Bistum|"
               "Landschaft|Talschaft|Distrikt|Kastlanei|Zenden|Pieve|Gouvernement|Mandement|Diözese|Fürstbistum")
QUALIFIER = re.compile(rf"\s+({_QUAL_WORDS})\b.*$")
_TITLE_CANTON = re.compile(r"\s+(?:[A-Z]{1,2}|Familie)$")


def hls_title_key(title: str) -> tuple[str, str]:
    """(name key, qualifier) of an HLS catalogue title: "Erlach, von" → ("erlach", ""),
    "Eschenbach Kloster" → ("eschenbach", "Kloster"), "Meyer (LU)" and "Meyer ZH, Rosen" → ("meyer", ""),
    "Belfort GR, Burg" → ("belfort", "Burg")."""
    t = re.sub(r"\s*\(.*?\)", "", title or "")
    quals = title_qualifiers(title)
    t = re.sub(r",.*$", "", t)
    t = _TITLE_CANTON.sub("", QUALIFIER.sub("", t))
    return norm(_PARTICLE.sub("", t.strip())), quals[0] if quals else ""


def title_qualifiers(title: str) -> list[str]:
    """All qualifiers of an HLS title: "Kyburg Grafschaft, Burg" is the article for both."""
    return re.findall(rf"(?:(?<=\s)|(?<=,))({_QUAL_WORDS})(?=,|\s|$)", re.sub(r"\s*\(.*?\)", "", title or ""))


# ── Cantons ──────────────────────────────────────────────────────────────────

CANTONS = {  # code: (names after «Kt.», adjectives before «Geschlecht/Familie»)
    "ZH": (["zürich", "zuerich", "zurich", "zürichbiet"], ["zürcher", "zürich"]),
    "BE": (["bern", "berne"], ["berner", "bernisch", "bernois"]),
    "LU": (["luzern", "lucerne"], ["luzerner", "luzernisch"]),
    "UR": (["uri"], ["urner"]),
    "SZ": (["schwyz"], ["schwyzer"]),
    "OW": (["obwalden", "unterwaldenob"], ["obwaldner"]),
    "NW": (["nidwalden", "unterwaldennid"], ["nidwaldner"]),
    "GL": (["glarus"], ["glarner"]),
    "ZG": (["zug"], ["zuger"]),
    "FR": (["freiburg", "fribourg"], ["freiburger", "fribourgeois"]),
    "SO": (["solothurn", "soleure"], ["solothurner"]),
    "BS": (["baselstadt", "basel-stadt", "basel"], ["basler", "baseler"]),
    "BL": (["baselland", "basel-land", "basellandschaft", "basel-landschaft"], ["baselbieter"]),
    "SH": (["schaffhausen"], ["schaffhauser"]),
    "AR": (["appenzella.rh", "appenzellausserrhoden", "appenzell-ausserrhoden", "appenzell"], ["appenzeller"]),
    "AI": (["appenzelli.rh", "appenzellinnerrhoden", "appenzell-innerrhoden"], []),
    "SG": (["st.gallen", "stgallen", "sanktgallen"], ["st.galler", "sanktgaller"]),
    "GR": (["graubünden", "graubuenden", "grisons", "graub."], ["bündner", "graubündner"]),
    "AG": (["aargau", "argovie"], ["aargauer", "aargauisch"]),
    "TG": (["thurgau", "thurgovie"], ["thurgauer", "thurgauisch"]),
    "TI": (["tessin", "ticino"], ["tessiner"]),
    "VD": (["waadt", "vaud", "pays de vaud", "paysdevaud"], ["waadtländer", "vaudois"]),
    "VS": (["wallis", "valais"], ["walliser"]),
    "NE": (["neuenburg", "neuchâtel", "neuchatel"], ["neuenburger", "neuchâtelois"]),
    "GE": (["genf", "genève", "geneve"], ["genfer", "genevois"]),
}
# towns that stand for their canton in «Familie in Davos», «Geschlecht von Sitten»
TOWNS = {
    "ZH": ["winterthur", "eglisau", "regensberg", "grüningen", "kyburg"],
    "BE": ["thun", "biel", "burgdorf", "langenthal", "aarberg", "erlach", "nidau", "büren", "unterseen",
           "interlaken", "laupen", "huttwil", "pruntrut", "porrentruy", "delsberg", "delémont", "neuenstadt",
           "laneuveville", "moutier", "st.immer", "brienz", "frutigen", "saanen", "zweisimmen"],
    "LU": ["sursee", "willisau", "sempach", "beromünster", "münster", "hochdorf", "entlebuch"],
    "UR": ["altdorf", "andermatt", "ursern", "flüelen", "silenen", "bürglen"],
    "SZ": ["einsiedeln", "küssnacht", "lachen", "arth", "steinen", "gersau", "march"],
    "OW": ["sarnen", "kerns", "sachseln", "giswil", "alpnach", "lungern", "engelberg"],
    "NW": ["stans", "buochs", "beckenried", "wolfenschiessen", "hergiswil"],
    "GL": ["näfels", "mollis", "schwanden", "netstal", "ennenda", "linthal"],
    "ZG": ["baar", "cham", "menzingen", "ägeri", "risch", "steinhausen"],
    "FR": ["murten", "morat", "bulle", "estavayer", "romont", "greyerz", "gruyère", "gruyères", "châtel-st.-denis"],
    "SO": ["olten", "grenchen", "balsthal", "dornach"],
    "BL": ["liestal", "sissach", "waldenburg", "läufelfingen"],
    "SH": ["stein a. rh.", "steinamrhein", "neunkirch", "hallau", "thayngen"],
    "AR": ["herisau", "trogen", "teufen", "urnäsch", "gais", "speicher", "heiden"],
    "AI": [],
    "SG": ["rapperswil", "wil", "rorschach", "altstätten", "lichtensteig", "wattwil", "sargans", "walenstadt",
           "uznach", "werdenberg", "toggenburg", "rheintal"],
    "GR": ["chur", "davos", "maienfeld", "ilanz", "thusis", "disentis", "poschiavo", "puschlav", "bergell",
           "engadin", "misox", "mesocco", "roveredo", "zuoz", "samaden", "scanfs", "klosters", "fläsch", "malans"],
    "AG": ["aarau", "baden", "zofingen", "lenzburg", "brugg", "rheinfelden", "bremgarten", "mellingen",
           "laufenburg", "kaiserstuhl", "klingnau", "zurzach", "muri"],
    "TG": ["frauenfeld", "diessenhofen", "bischofszell", "arbon", "weinfelden", "steckborn"],
    "TI": ["bellinzona", "lugano", "locarno", "mendrisio", "airolo", "faido", "biasca", "ascona", "leventina"],
    "VD": ["lausanne", "vevey", "morges", "yverdon", "nyon", "moudon", "payerne", "orbe", "aigle", "rolle",
           "cossonay", "grandson", "avenches", "lutry", "coppet", "montreux"],
    "VS": ["sitten", "sion", "brig", "visp", "leuk", "siders", "sierre", "st.maurice", "martigny", "monthey",
           "naters", "goms", "raron"],
    "NE": ["lelocle", "lachaux-de-fonds", "lachauxdefonds", "boudry", "valangin", "môtiers", "travers",
           "colombier", "landeron"],
    "GE": ["carouge"],
}
_KT = r"(?:kt[es]?\.|kanton(?:e|s)?|kantonen|cant\.|canton)(?:(?:,|und|u\.|amt(?:s?bez\.)?|bez\.|gem\.|stadt)*)(?:de)?"
_NOUN = r"(?:geschlecht|famili|patrizi|burger|ratsgeschlecht|landleute|adel|freiherren|ministerialen|bürger)"


def cantons_in(text: str | None, n: int = 400) -> set[str]:
    """Cantons named at the head of an HBLS article: «(Kt. Bern, Amtsbez. …», «Familien der Kte. Bern und
    Schwyz», «Berner Geschlecht», «Burgergeschlecht der Stadt Bern». Read on the squeezed text, so letter-spaced
    words count as well."""
    s = squeeze(text, n)
    found = set()
    for code, (names, adjs) in CANTONS.items():
        # the squeezed text has no word ends: only short names need a guard («wil» ≠ «wiler»)
        places = "|".join([re.escape(x) for x in names]
                          + [re.escape(x) + (r"(?![a-zäöü])" if len(x) <= 4 else "") for x in TOWNS.get(code, [])])
        nm = "(?:" + "|".join(re.escape(x) for x in names) + ")"
        pl = "(?:" + places + ")"
        if (re.search(_KT + nm, s)
                or re.search(r"(?:kte\.|kantone)[a-zäöü.,-]{0,40}(?:und|u\.|,)" + nm, s)
                or re.search(r"(?:stadt|landschaft|republik)" + pl, s)
                or re.search(r"\((?:" + places + r")[),]", s)
                or re.search(r"(?:familie|famille|geschlecht|bürger|burger)[a-zäöü]{0,10}"
                             r"(?:in|von|zu|aus|der|des|im|de|du)(?:stadt|landschaft|amtes|amtsbez\.)?" + pl, s)
                or re.search(r"(?:in|zu)(?:" + places + r")(?:eingebürgert|verbürgert|ansässig|verbreitet|"
                             r"niedergelassen)", s)
                or re.search(r"(?:" + places + r")er(?:e|es|s)?" + _NOUN, s)
                or re.search(r"^(?:\(.*?\)\.?)?(?:von|aus)(?:" + places + r")[.,;(]", s)
                or any(re.search(re.escape(adj) + r"(?:e|er|es)?(?:" + _NOUN + r"|[a-zäöü]{0,18}(?:geschlecht|famili))", s) for adj in adjs)):
            found.add(code)
    # the undivided names stand for both halves
    if re.search(_KT + r"unterwalden(?!ob|nid)", s):
        found |= {"OW", "NW"}
    if re.search(_KT + r"appenzell(?!er|a\.|i\.|-|aus|inn)", s):
        found |= {"AR", "AI"}
    if {"BS", "BL"} <= found and not re.search(r"baselstadt|basel-stadt|stadtbasel", s):
        found.discard("BS")  # «Basel-Landschaft» also hits plain «basel»
    return found


def hls_cantons(article: dict) -> set[str]:
    """Cantons of an HLS article from its place classification ("Schweiz -> BE"). The HBLS knows no canton Jura:
    what the HLS puts in JU it puts in Bern."""
    out = set()
    for pc in article.get("place_class") or []:
        m = re.match(r"Schweiz -> ([A-Z]{2})\b", pc)
        if m:
            out.add("BE" if m.group(1) == "JU" else m.group(1))
    return out


def hls_span(article: dict) -> tuple[int, int] | None:
    """(first, last) year of an HLS article's half-century slots ("1401–1450")."""
    ys = [int(y) for slot in article.get("time_span") or [] for y in re.findall(r"\d{3,4}", slot)]
    return (min(ys), max(ys)) if ys else None


def years_in(text: str | None) -> list[int]:
    """Years 900–1934 mentioned in an HBLS text (the HBLS appeared 1921–1934)."""
    return [int(y) for y in re.findall(r"(?<!\d)(9\d\d|1[0-8]\d\d|19[0-3]\d)(?!\d)", text or "")]


# ── Article types ────────────────────────────────────────────────────────────

# literature abbreviations that the old segmentation took for headwords (plan, step 2)
STOP_HEADWORDS = {"SKL", "SZGL", "LLH", "DHV", "HBLS", "ADB", "ASI", "AHS", "GLS", "QSG", "MAGZ", "JSG", "ASA",
                  "ZSK", "NZZ", "SIEHE", "LL", "DHBS", "AGS", "BSG", "ZT", "MDR", "AS", "ASG", "SBB", "UB",
                  "STAZ", "STAB", "STAL", "STAF", "STAS", "WAPPENBUCH", "NACHTRAG", "NACHTRÆGE", "BERICHTIGUNGEN"}

_GEO_HEAD = re.compile(r"^\(?\s*(?:kte?\.|kanton|cant\.|canton)")
_GEO_START = re.compile(r"^(?:polit|gem\.|gemeinde|dorf|pfarrdorf|kirchdorf|weiler|städtchen|stadt|"
                        r"ortschaft|schloss|burg|burgruine|ruine|kloster|stift|herrschaft|landvogtei|vogtei|"
                        r"bezirk|amtsbez|hof|alp|pass|see|fluss|tal|village|commune|hameau|château)")
# «(VON).», «(FREIE VON).», «(HERREN VON).», «von. Thurgauisches …»: the article is about the family
_FAM_HEAD = re.compile(r"^(?:\((?:freie|herren|grafen|edle|ritter|freiherren)?von\)|von[.,;])")
# «(LANDVOGTEI).», «(SCHLOSS).», «(KLOSTER).»: the place in the qualifier
_GEO_PAREN = re.compile(r"^\((?:landvogtei|vogtei|schloss|burg|kloster|stift|herrschaft|grafschaft|amt|bezirk|"
                        r"amtsbezirk|propstei|priorat|kommende|abtei|gemeinde|dorf)\)")
_FAM = re.compile(r"geschlecht|famili|famille|ratsherrengeschl|patriziergeschl")
_BIO = re.compile(r"\*[^*]{0,25}?\d{4}|\b\d{4}\s*-\s*\d{4}\b")


def article_kind(headword: str | None, text: str | None) -> str:
    """fam / geo / bio / other / skip from the head of the article (text without the headword, see body_of)."""
    hw = (headword or "").strip().upper()
    if not hw or hw in STOP_HEADWORDS or not re.search(r"[aeiouy]", norm(hw)) or not text:
        return "skip"
    s = squeeze(text, 600)
    if re.match(r"^siehe", s):
        return "skip"  # cross reference («Siehe ABERLI»)
    if _FAM_HEAD.match(s):
        return "fam"
    if _GEO_HEAD.match(s) or "gls)" in s[:140] or "s.gls" in s[:140] or _GEO_PAREN.match(s):
        return "geo"
    if _FAM.search(s[:250]):
        return "fam"
    if _GEO_START.match(s):
        return "geo"
    if _BIO.search((text or "")[:200]):
        return "bio"
    if _FAM.search(s):
        return "fam"
    return "other"


# a cross reference with a word before it: «Familien verschiedener Kantone. Siehe ROTH.», not «(… Siehe GLS)»
_SEE = re.compile(r"(?:^|[.)] )\W*Siehe (?!auch\b|GLS\b)[A-ZÄÖÜÆŒÉÈ]{2}")
# an article that names persons only, as the supplement of vol. VIII does: «* DEGEN. — MAX, * 1884 in …»
_PERSONS_ONLY = re.compile(r"^(?:\([^)]*\)[.,]?\s*)?(?:von\.\s*)?—\s*(?:\d+\.\s*)?[A-ZÄÖÜÆŒÉÈ]{2}")


def kind_of(headword: str, text: str, typ: str | None) -> str:
    """What to look for in the HLS. The type of the rebuild is right for about four in five articles, so the head
    of the article is read as well: a «(Kt. …, S. GLS)» is a place whatever the type says, «NAME, VORNAME» a
    person, and an article typed `tem` or `geo` that opens as a family is one."""
    names, given = person_parts(headword, text, typ)
    body = body_of(headword, text)
    read = article_kind(names[-1] if names else "", body)
    if typ == "verweis" or read == "skip" or (len(body) < 200 and _SEE.search(body)):
        return "skip"
    s = squeeze(body, 600)
    head = re.sub(r"^\((?!kte?\.|kanton)[^)]*\)\.?", "", s)  # «SAN JORIO (JŒRISBERG) (Kt. Tessin …»
    if _GEO_HEAD.match(head) or _GEO_PAREN.match(s) or re.search(r"gls\b", s[:140]):
        return "geo"
    if typ == "fam" and not headword_parts(headword)[1]:
        return "fam"  # «ZAHN. CHRISTIAN, …»: its persons are members
    if given or (typ == "bio" and read != "fam"):
        return "bio"  # since 2026.12-ocr2 a person article carries its person as a member (source `bio`)
    if typ == "fam":
        return "fam"
    if typ == "geo":
        return "fam" if read == "fam" and not _GEO_START.match(s) else "geo"
    return read if typ in ("tem", "bio", None) else "other"


# ── HLS client (plain JSON-RPC over streamable HTTP; the server is stateless) ──

class HLS:
    """Throttled, cached tool calls to the HLS MCP server. Every answer is stored by (tool, arguments);
    a re-run makes no network calls for what it has seen. `offline=True` raises on a cache miss (tests)."""

    def __init__(self, cache: str | Path, url: str | None = None, auth: str | None = None,
                 min_interval: float = 0.5, offline: bool = False):
        self.url = url or os.environ.get("HLS_MCP_URL", DEFAULT_URL)
        self.auth = auth if auth is not None else os.environ.get("HLS_MCP_AUTH", "")
        self.min_interval = min_interval
        self.offline = offline
        self._last = 0.0
        self.calls = 0
        self.db = sqlite3.connect(str(cache))
        self.db.execute("CREATE TABLE IF NOT EXISTS calls (tool TEXT, args TEXT, result TEXT, "
                        "fetched TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(tool, args))")

    def call(self, tool: str, **args):
        key = json.dumps(args, sort_keys=True, ensure_ascii=False)
        row = self.db.execute("SELECT result FROM calls WHERE tool=? AND args=?", (tool, key)).fetchone()
        if row:
            return json.loads(row[0])
        if self.offline:
            raise LookupError(f"not cached: {tool} {key}")
        result = self._post(tool, args)
        self.db.execute("INSERT OR REPLACE INTO calls(tool, args, result) VALUES (?,?,?)",
                        (tool, key, json.dumps(result, ensure_ascii=False)))
        self.db.commit()
        return result

    def _post(self, tool: str, args: dict, tries: int = 4):
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": "2025-06-18"}
        if self.auth:
            headers["Authorization"] = self.auth
        for attempt in range(tries):
            try:
                self._last = time.monotonic()
                self.calls += 1
                req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=headers)
                with urllib.request.urlopen(req, timeout=60) as r:
                    return parse_tool_result(r.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == tries - 1 or (isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404)):
                    raise
                time.sleep(5 * 2 ** attempt)


def parse_tool_result(raw: str):
    """The tool's result from a JSON or SSE answer: structuredContent (unwrapped from {"result": …}),
    else the JSON in the first text content."""
    msg = None
    if raw.lstrip().startswith("{"):
        msg = json.loads(raw)
    else:
        for line in raw.splitlines():
            if line.startswith("data:"):
                msg = json.loads(line[5:].strip())
                if "result" in msg or "error" in msg:
                    break
    if msg is None:
        raise ValueError("no JSON-RPC message in answer")
    if "error" in msg:
        raise RuntimeError(f"HLS error: {msg['error']}")
    res = msg["result"]
    if res.get("isError"):
        raise RuntimeError(f"HLS tool error: {res.get('content')}")
    payload = res.get("structuredContent")
    if payload is None:
        content = res.get("content") or []
        payload = json.loads(content[0]["text"]) if content else None
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def lexical_qualifier(classes) -> str:
    """Qualifier of an HLS place article from its lexical class, for titles without one."""
    txt = " ".join(classes or [])
    if "Gemeinde" in txt or "Dorf" in txt or "Stadt" in txt:
        return ""
    for word, qual in (("Kloster", "Kloster"), ("Burg", "Burg"), ("Schloss", "Schloss"), ("Herrschaft", "Herrschaft"),
                       ("Vogtei", "Vogtei"), ("Grafschaft", "Grafschaft")):
        if word in txt:
            return qual
    return ""


class Catalogue:
    """HLS titles of one category, by name key."""

    def __init__(self, hls: HLS, category: str, page: int = 500):
        self.by_key: dict[str, list[dict]] = defaultdict(list)
        self.rows: list[dict] = []
        off = 0
        while True:
            rows = hls.call("list_articles_by_category", category=category, limit=page, offset=off) or []
            self.rows += rows
            if len(rows) < page:
                break
            off += page
        for r in self.rows:
            key, qual = hls_title_key(r.get("title", ""))
            if not qual:  # «Feldbach» is the convent: the lexical class says what the title does not
                qual = lexical_qualifier(r.get("lexical_class"))
            r["_key"], r["_qual"] = key, qual
            # one article can stand for several things («Kyburg Grafschaft, Burg»)
            r["_groups"] = {QUAL_GROUP.get(q, q) for q in title_qualifiers(r.get("title", "")) or [qual]}
            if key:
                self.by_key[key].append(r)
        self._keys = list(self.by_key)

    def exact(self, key: str) -> list[dict]:
        return list(self.by_key.get(key, []))

    def near(self, key: str, cutoff: float = 0.9) -> list[dict]:
        """Different but near-identical spellings (Kistler/Kistlerr), for the level «möglich» only."""
        if len(key) < 5:
            return []
        hits = difflib.get_close_matches(key, self._keys, n=3, cutoff=cutoff)
        return [r for k in hits if k != key for r in self.by_key[k]]


class Persons:
    """All HLS persons, by family name."""

    def __init__(self, hls: HLS, page: int = 500):
        self.by_key: dict[str, dict[str, dict]] = defaultdict(dict)
        self.ids: set[str] = set()
        off = 0
        while True:
            rows = hls.call("list_persons", limit=page, offset=off) or []
            for r in rows:
                self.ids.add(r["article_id"])
                for k in self.keys(r.get("family_name") or ""):
                    self.by_key[k][r["article_id"]] = r
            if len(rows) < page:
                break
            off += page

    @staticmethod
    def keys(name: str) -> set[str]:
        """«de La Harpe» is found as LA HARPE, LAHARPE and HARPE, de la."""
        return {k for k in (norm(_PARTICLE.sub("", name)), norm(strip_particles(name))) if k}

    def named(self, names: list[str]) -> list[dict]:
        found = {}
        for n in names:
            for k in self.keys(n):
                found.update(self.by_key.get(k, {}))
        return list(found.values())


# ── Matching ─────────────────────────────────────────────────────────────────

def _down(level: str) -> str | None:
    i = LEVELS.index(level)
    return LEVELS[i + 1] if i + 1 < len(LEVELS) else None


SETTLEMENT = re.compile(r"^(?:\(.*?\)\.?)?(?:polit|gem\.|gemeinde|dorf|pfarrdorf|kirchdorf|weiler|städtchen|stadt|"
                        r"ortschaft|village|commune|hameau|zweigem|kirchgem|bezirkshauptort)")


QUAL_GROUP = {"": "", "Gemeinde": "", "Dorf": "", "Weiler": "",
              "Burg": "burg", "Schloss": "burg",
              "Kloster": "kloster", "Stift": "kloster", "Abtei": "kloster", "Propstei": "kloster",
              "Priorat": "kloster", "Kommende": "kloster",
              "Herrschaft": "herrschaft", "Landvogtei": "herrschaft", "Vogtei": "herrschaft", "Amt": "herrschaft",
              "Amtsbezirk": "herrschaft", "Bezirk": "herrschaft", "Grafschaft": "herrschaft",
              "Freiherrschaft": "herrschaft", "Gericht": "herrschaft", "Distrikt": "herrschaft",
              "Kastlanei": "herrschaft", "Zenden": "herrschaft", "Pieve": "herrschaft", "Gouvernement": "herrschaft",
              "Mandement": "herrschaft", "Bistum": "bistum", "Diözese": "bistum", "Fürstbistum": "bistum"}
_FORMER = re.compile(r"^(?:ehemalige?[rsn]?|ehem\.|alte[rs]?|frühere?[rsn]?|einstige?[rsn]?|abgegangene?[rsn]?|†|"
                     r"zerfallene?[rs]?|verschwundene?[rs]?|kleine?[rs]?)+")
_FORMER_WORDS = re.compile(r"^(?:(?:ehemal\w*|ehem\.|alte[rs]?|frühere?\w*|einstige?\w*|†)\s+)+", re.IGNORECASE)


def place_kind(text: str) -> str:
    """'' (a settlement or unknown) or the HLS qualifier the HBLS article is about (Kloster, Burg …)."""
    s = squeeze(text, 200)
    m = _GEO_PAREN.match(s)
    if m:
        s = m.group(0).strip("()")
    else:
        s = re.sub(r"^(?:\(.*?\)[.,]?)+", "", s)  # drop «(Kt. Bern, Amtsbez. Erlach. S. GLS).»
        s = _FORMER.sub("", s)
        # «Ehemalige Cisterzienser-Abtei»; one word, not «Dorf in der Kirchgem. Klosters» or «Gemeindeabteilung»
        first = _FORMER_WORDS.sub("", re.sub(r"^(?:\([^)]*\)[.,]?\s*)+", "", text or "")).split(None, 1)
        if first and re.search(r"(?:kloster|abtei)(?!s\b|lung)", first[0].lower()):
            return "Kloster"
        if s.startswith("burger"):
            return ""
    for word, qual in (("kloster", "Kloster"), ("abtei", "Kloster"), ("kommende", "Kommende"), ("stift", "Stift"),
                       ("burgruine", "Burg"), ("burg", "Burg"), ("schloss", "Schloss"),
                       ("herrschaft", "Herrschaft"), ("landvogtei", "Landvogtei"), ("vogtei", "Vogtei"),
                       ("grafschaft", "Grafschaft"), ("amtsbezirk", "Amtsbezirk"), ("amt", "Amt"),
                       ("bezirk", "Bezirk"), ("propstei", "Propstei"), ("priorat", "Priorat")):
        if s.startswith(word):
            return qual
    return ""


def match_named(kind: str, headword: str, text: str, cat: Catalogue, hls: HLS, branch_cantons=()) -> dict:
    """Family or place article → {"level", "hls_id", "why"} or {"level": "mehrdeutig"/None, …}. The cantons are
    those of the article head and, for a family, of its branches («C. Kanton Schwyz»)."""
    keys = [norm(_PARTICLE.sub("", n)) for n in person_parts(headword, text)[0]]
    key = keys[0]
    text = body_of(headword, text)
    m = re.search(r"\((?:im )?(?:Kte?s?\.|Kanton)[^)]*\)", text[:200]) if kind == "geo" else None
    hb_cant = cantons_in(m.group(0)) if m else set()  # «(Kt. Appenzell A. Rh., …)», not the «Kt. Zürich» further on
    hb_cant = hb_cant or cantons_in(text)
    for c in branch_cantons if kind == "fam" else ():
        hb_cant |= cantons_in(f"Kt. {re.sub('^Kanton ', '', c)}")
    cands = []
    want = QUAL_GROUP.get(place_kind(text), "") if kind == "geo" else None
    for k in keys:
        cands = [c for c in cat.exact(k) if want is None or want in c["_groups"]]
        if cands:
            key = k
            break
    near = False
    if not cands:
        cands = [c for c in cat.near(key) if want is None or want in c["_groups"]]
        near = True
    if not cands:
        return {"level": None, "why": "kein HLS-Titel"}
    info = []
    for c in cands:
        art = hls.call("get_article", article_id=c["id"]) or {}
        info.append((c, hls_cantons(art), hls_span(art)))
    hb_years = years_in(text)
    hb_span = (min(hb_years), max(hb_years)) if hb_years else None

    def span_ok(span):
        # families only: a place lives on, and its HLS time span says little
        if kind != "fam" or not hb_span or not span:
            return True
        return hb_span[0] <= span[1] + 100 and span[0] <= hb_span[1] + 100

    agree = [x for x in info if hb_cant and x[1] & hb_cant]
    if len(agree) > 1:
        return {"level": "mehrdeutig", "candidates": [x[0]["id"] for x in agree],
                "why": f"mehrere HLS-Artikel «{key}» im Kanton {'/'.join(sorted(hb_cant))}"}
    if len(agree) == 1:
        c, cc, span = agree[0]
        level = "möglich" if near else "sicher"
        why = (f"Name {'ähnlich' if near else 'gleich'} ({c['title']}), Kanton {'/'.join(sorted(cc & hb_cant))}"
               + ("" if len(info) == 1 else f", unter {len(info)} gleichnamigen"))
    elif len(info) == 1 and not near:
        c, cc, span = info[0]
        if hb_cant and cc:
            # in the sample, 3 of 4 such cases were another family or place of the same name: review, not link
            return {"level": "prüfen", "candidates": [c["id"]],
                    "why": f"Name gleich ({c['title']}), Kanton verschieden: HBLS {'/'.join(sorted(hb_cant))}, "
                           f"HLS {'/'.join(sorted(cc))}"}
        else:
            only = kind == "fam" and _PERSONS_ONLY.match(text)
            level = "möglich" if only else "wahrscheinlich"
            why = (f"Name gleich ({c['title']}), einziger HLS-Titel, Kanton nicht prüfbar"
                   + ("; HBLS nennt nur Personen" if only else ""))
    else:
        return {"level": "mehrdeutig" if len(info) > 1 else None,
                "candidates": [x[0]["id"] for x in info],
                "why": (f"{len(info)} HLS-Artikel «{key}», Kanton entscheidet nicht" if len(info) > 1
                        else "nur ähnlicher Name, Kanton nicht bestätigt")}
    if not span_ok(span):
        level = _down(level)
        why += f"; Zeit passt nicht (HBLS {hb_span[0]}–{hb_span[1]}, HLS {span[0]}–{span[1]})"
        if level is None:
            return {"level": None, "why": why}
    return {"level": level, "hls_id": c["id"], "why": why}


def _year(d) -> int | None:
    m = re.match(r"\s*(\d{3,4})", str(d or ""))
    return int(m.group(1)) if m else None


def given_key(given: str | None) -> list[str]:
    """Given names as compare keys; drops OCR junk letters after a name («Hans Jakobf» stays two names)."""
    return [norm(g) for g in re.split(r"[\s\-,]+", given or "")
            if len(norm(g)) >= 2 and not re.fullmatch(r"[IVX]+\.?", g)]


def match_person(given: str | None, birth: int | None, death: int | None, cands: list[dict]) -> dict:
    """One HBLS person (given name, birth and death year) against HLS persons of the same family name."""
    gk = given_key(given)
    if not gk or not (birth or death):
        return {"level": None, "why": "Vorname oder Lebensdaten fehlen"}
    scored = []
    for c in cands:
        ck = given_key(c.get("first_name"))
        if not ck:
            continue
        if gk == ck:
            name_ok = "gleich"
        elif gk[0] == ck[0]:
            name_ok = "erster Vorname gleich"
        elif difflib.SequenceMatcher(None, " ".join(gk), " ".join(ck)).ratio() >= 0.85:
            name_ok = "ähnlich"
        else:
            continue
        hb, hd = _year(c.get("birth_date")), _year(c.get("death_date"))
        pairs = [(a, b) for a, b in ((birth, hb), (death, hd)) if a and b]
        if not pairs:
            continue
        diffs = [abs(a - b) for a, b in pairs]
        if max(diffs) > 5:
            continue  # a contradicting year: another person
        exact = sum(d <= 1 for d in diffs)
        if exact == 2:
            level = "sicher"
        elif exact == 1 and max(diffs) <= 1:
            level = "wahrscheinlich"
        else:
            level = "möglich"
        if name_ok == "ähnlich":
            level = "möglich"
        parts = []
        if birth and hb:
            parts.append(f"* {birth}/{hb}")
        if death and hd:
            parts.append(f"† {death}/{hd}")
        why = f"Vorname {name_ok} ({c.get('first_name')}), " + ", ".join(parts) + " (HBLS/HLS)"
        scored.append((LEVELS.index(level), c, level, why))
    if not scored:
        return {"level": None, "why": "kein HLS-Kandidat mit passendem Vornamen und Daten"}
    scored.sort(key=lambda x: x[0])
    best = [x for x in scored if x[0] == scored[0][0]]
    if len(best) > 1:
        return {"level": "mehrdeutig", "candidates": [x[1].get("article_id") for x in best],
                "why": f"{len(best)} HLS-Personen gleich gut ({best[0][2]})"}
    _, c, level, why = best[0]
    return {"level": level, "hls_id": c.get("article_id") or re.sub(r"^per-", "", c.get("id", "")), "why": why}


def better_only(results: list[tuple]) -> list[tuple]:
    """One HLS person is one member of the family: where two members of an article point to the same HLS article,
    the better level wins («Hans» * 1560 † 1622 over «Hans» † 1620). Equal ones stay."""
    best: dict[str, int] = {}
    for _, r in results:
        if r["level"] in LEVELS:
            i = LEVELS.index(r["level"])
            best[r["hls_id"]] = min(i, best.get(r["hls_id"], i))
    return [(m, {"level": None, "why": "ein anderes Mitglied passt besser"}
             if r["level"] in LEVELS and LEVELS.index(r["level"]) > best[r["hls_id"]] else r) for m, r in results]


# ── Run ──────────────────────────────────────────────────────────────────────

OUT_SCHEMA = """
CREATE TABLE IF NOT EXISTS article_links (
    hbls_id    TEXT NOT NULL,      -- articles.stable_id or members.stable_id
    hls_id     TEXT NOT NULL,      -- HLS article number, e.g. 023797
    level      TEXT NOT NULL CHECK (level IN ('sicher','wahrscheinlich','möglich')),
    why        TEXT,
    kind       TEXT,               -- fam / geo / bio / member
    article_id INTEGER,            -- row id in the input DB (not stable)
    member_n   INTEGER,
    PRIMARY KEY (hbls_id, hls_id)
);
CREATE TABLE IF NOT EXISTS article_link_review (
    hbls_id    TEXT NOT NULL,
    kind       TEXT,
    article_id INTEGER,
    member_n   INTEGER,
    why        TEXT,
    candidates TEXT                -- JSON list of HLS ids
);
CREATE TABLE IF NOT EXISTS link_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def run(db: str, out: str, hls: HLS, kinds=("fam", "geo", "bio", "member"), limit: int | None = None,
        log=lambda m: print(m, flush=True)) -> dict:
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dst = sqlite3.connect(out)
    dst.executescript(OUT_SCHEMA)
    dst.execute("DELETE FROM article_links")
    dst.execute("DELETE FROM article_link_review")
    cats = {}
    stats: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def store(kind, hid, aid, mn, res):
        lvl = res.get("level")
        stats[kind][lvl or "kein"] += 1
        if lvl in LEVELS:
            dst.execute("INSERT INTO article_links VALUES (?,?,?,?,?,?,?)",
                        (hid, res["hls_id"], lvl, res["why"], kind, aid, mn))
        elif lvl in ("mehrdeutig", "prüfen"):
            dst.execute("INSERT INTO article_link_review VALUES (?,?,?,?,?,?)",
                        (hid, kind, aid, mn, res["why"], json.dumps(res.get("candidates", []))))

    rows = src.execute("SELECT id, stable_id, headword, article_text, type FROM articles ORDER BY id").fetchall()
    if limit:
        rows = rows[:limit]
    members, branches = defaultdict(list), defaultdict(list)
    for r in src.execute("SELECT article_id, stable_id, given, birth_year, death_year, member_n, source FROM members "
                         "ORDER BY article_id, id"):
        members[r[0]].append(r[1:])
    for aid, canton in src.execute("SELECT article_id, canton FROM branches WHERE canton IS NOT NULL"):
        branches[aid].append(canton)
    persons = Persons(hls) if {"bio", "member"} & set(kinds) else None
    for n, (aid, hid, hw, text, typ) in enumerate(rows, 1):
        kind = kind_of(hw, text, typ)
        names, given = person_parts(hw, text, typ)
        stats["_types"][kind] += 1
        mem = members.get(aid, [])
        if kind in ("fam", "geo") and kind in kinds:
            if kind not in cats:
                cats[kind] = Catalogue(hls, kind)
            store(kind, hid, aid, None, match_named(kind, hw, text, cats[kind], hls, branches.get(aid, ())))
        elif kind == "bio":
            # the person of the article: the member the rebuild made of it, else the one with the forename
            own = ([m for m in mem if m[5] == "bio"] or [m for m in mem if given and given_key(m[1]) == given_key(given)])[:1]
            if not given and own and norm(own[0][1]) != norm(names[0]):
                given = own[0][1]  # «WIDERHOLD (WIEDERHOLD), KONRAD»: the rebuild cut the headword before the forename

            mem = [m for m in mem if m not in own]  # the person of the article: one link, not two
            if "bio" in kinds and given:
                b, d = own[0][2:4] if own else life_years(after_name(hw, text))
                store("bio", hid, aid, None, match_person(given, b, d, persons.named(names)))
        if mem and kind != "geo" and "member" in kinds:
            cands = persons.named(names)
            res = [(m, match_person(m[1], m[2], m[3], cands)) for m in mem]
            for m, r in better_only(res):
                store("member", m[0], aid, m[4], r)
        if n % 2000 == 0:
            dst.commit()
            log(f"{n}/{len(rows)} Artikel, {hls.calls} HLS-Aufrufe")
    # REBER is near to the HLS Räber, but the HBLS has its own article RÆBER
    stats["_dropped"]["ähnlicher Name, HLS-Artikel gehört einem gleichnamigen"] = dst.execute(
        "DELETE FROM article_links WHERE why LIKE 'Name ähnlich%' AND EXISTS (SELECT 1 FROM article_links o WHERE "
        "o.hls_id = article_links.hls_id AND o.kind = article_links.kind AND o.why LIKE 'Name gleich%')").rowcount
    version = src.execute("SELECT value FROM meta WHERE key = 'data_version'").fetchone() \
        if src.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone() else None
    meta = {"input": str(db), "data_version": version[0] if version else "", "hls_url": hls.url, "built": time.strftime("%Y-%m-%d %H:%M"),
            "stats": json.dumps({k: dict(v) for k, v in stats.items()}, ensure_ascii=False)}
    dst.executemany("INSERT OR REPLACE INTO link_meta VALUES (?,?)", meta.items())
    dst.commit()
    return {k: dict(v) for k, v in stats.items()}


INSTALL_SCHEMA = """
CREATE TABLE article_links (
    hbls_id TEXT NOT NULL,   -- articles.stable_id or members.stable_id
    hls_id  TEXT NOT NULL,   -- HLS article number, e.g. 023797
    level   TEXT NOT NULL,
    why     TEXT,
    kind    TEXT,            -- fam / geo / bio / member
    PRIMARY KEY (hbls_id, hls_id)
);
CREATE INDEX ix_article_links_hls ON article_links(hls_id);
"""


def install(links: str, target: str, levels=("sicher",)) -> int:
    """Copy the links of the given levels into an HBLS database as the table `article_links` (replacing it), with a
    `meta` row `hls_links`. Refuses unless the links were computed on the same `data_version` and every `hbls_id`
    exists in the target: a rebuild changes ids, and links from another build would point at the wrong items."""
    src = sqlite3.connect(f"file:{links}?mode=ro", uri=True)
    lmeta = dict(src.execute("SELECT key, value FROM link_meta"))
    dst = sqlite3.connect(target)
    have = dst.execute("SELECT value FROM meta WHERE key = 'data_version'").fetchone()
    if not have or lmeta.get("data_version") != have[0]:
        raise ValueError(f"links computed on {lmeta.get('data_version')!r}, target is {have[0] if have else None!r}")
    q = ",".join("?" * len(levels))
    rows = src.execute(f"SELECT hbls_id, hls_id, level, why, kind FROM article_links WHERE level IN ({q})",
                       tuple(levels)).fetchall()
    known = {r[0] for t in ("articles", "members") for r in dst.execute(f"SELECT stable_id FROM {t}")}
    unknown = [r[0] for r in rows if r[0] not in known]
    if unknown:
        raise ValueError(f"{len(unknown)} ids not in the target, e.g. {unknown[:3]}")
    with dst:
        dst.execute("DROP TABLE IF EXISTS article_links")
        for stmt in INSTALL_SCHEMA.strip().split(";"):
            if stmt.strip():
                dst.execute(stmt)
        dst.executemany("INSERT INTO article_links VALUES (?,?,?,?,?)", rows)
        dst.execute("INSERT OR REPLACE INTO meta VALUES ('hls_links', ?)", (json.dumps(
            {"levels": list(levels), "links": len(rows), "data_version": have[0], "computed": lmeta.get("built"),
             "hls_url": lmeta.get("hls_url"), "method": "rebuild/hls_links.py, see rebuild/hls_links.md"},
            ensure_ascii=False),))
    return len(rows)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["install"]:
        ap = argparse.ArgumentParser(description="copy links into an HBLS database as article_links")
        ap.add_argument("links", help="output database of a run")
        ap.add_argument("target", help="HBLS database to write into")
        ap.add_argument("--levels", default="sicher")
        a = ap.parse_args(argv[1:])
        print(f"{install(a.links, a.target, tuple(a.levels.split(',')))} Verknüpfungen in {a.target}")
        return
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", required=True, help="HBLS database (read only)")
    ap.add_argument("--out", required=True, help="output database with article_links")
    ap.add_argument("--cache", default="hls_cache.db", help="cache of HLS answers")
    ap.add_argument("--kinds", default="fam,geo,bio,member")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--interval", type=float, default=0.5, help="seconds between HLS calls")
    a = ap.parse_args(argv)
    hls = HLS(a.cache, min_interval=a.interval)
    stats = run(a.db, a.out, hls, kinds=tuple(a.kinds.split(",")), limit=a.limit)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    print(f"{hls.calls} HLS-Aufrufe (Rest aus dem Cache)", file=sys.stderr)


if __name__ == "__main__":
    main()
