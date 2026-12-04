"""Cut the page OCR into articles (rebuild, step 2).

The OCR marks a headword as `**HEADWORD**` at the start of a paragraph (rebuild/ocr.py). A paragraph
that starts a page or column without one continues the article before it, across columns and pages.
A headword is accepted when it is mostly capitals and not a literature abbreviation (stoplist; the
bibliographic abbreviations of the volumes, rebuild/stoplist.txt). Headwords out of alphabetical
order are kept but listed for review (`flags`), never dropped silently.

Output: one dict per article — volume, pdf_page, printed_page, column, headword, text, type (verweis or
a first guess fam/bio/geo/tem, refined by rebuild/structure.py), target (for a verweis), flags.

  python -m rebuild.segment --out articles.jsonl [--mode columns] [--volume 4]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from pathlib import Path

from .check import READ, coverage, invented, layers
from .evaluate import key

HERE = Path(__file__).parent
# the seed list in the repo, plus the sigla rebuild/abbrev.py read from the volumes (kept with the build data)
EXTRA_STOPLIST = Path(os.environ.get("HBLS_BUILD", Path.home() / "hbls_build")) / "stoplist_extra.txt"
STOPLIST = {ln.split("#")[0].strip() for f in (HERE / "stoplist.txt", EXTRA_STOPLIST) if f.exists()
            for ln in f.read_text().splitlines()} - {""}

# "**KISTLER.** Familien …"; the supplement (VIII) marks new articles with a leading star: "* **HOFER.** — …"
_HEAD = re.compile(r"^(?:\*\s+)?\*\*(.+?)\*\*(.*)$")
# what follows the bold part and still belongs to the headword: "**HALLAU**, von." "**KISSLING**, RICHARD, Bildhauer"
_PARTICLE = r"(?:von|vom|der|de|des|di|du|la|le|zur|zum|VON|VOM|DER|DE|DES|DI|DU|LA|LE|ZUR|ZUM)"
_SUFFIX = re.compile(rf"^\s*,\s*((?:{_PARTICLE}|[A-ZÄÖÜÆŒ][A-ZÄÖÜÆŒ\-]+)(?:\s+(?:{_PARTICLE}|[A-ZÄÖÜÆŒ][A-ZÄÖÜÆŒ\-]+))*)(?=[\s.,;(]|$)")
_HEADER = re.compile(r"^\[HEADER\]\s*(.*)$")
_COL = re.compile(r"^\[COL \d\]\s*$")
# a bold line with nothing after it and no full stop: a running head ("**SCHWYZ**"), not "**KLOSTER.**"
_BARE_BOLD = re.compile(r"^\*\*[^*]{1,60}[^.*]\*\*$")
_RUNNING = re.compile(r"^[A-ZÄÖÜÆŒ0-9][A-ZÄÖÜÆŒ0-9 ,.'’()\-]{1,60}$")  # a stray running head line


def printed_number(header: str) -> int | None:
    nums = [int(x) for x in re.findall(r"\b(\d{1,4})\b", header)]
    return nums[0] if nums else None


def caps_share(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    return sum(c.isupper() for c in letters) / len(letters) if letters else 0.0


def clean_headword(h: str) -> str:
    h = h.strip().rstrip(".,:;").strip()
    h = re.sub(r"([ÄÖÆŒ])E(?=[^AEIOUÄÖÜ\s,][A-ZÄÖÜ])", r"\1", h)   # the ligature Œ read as Ö and E (KÖECHLIN), not STAËL
    return re.sub(r"\s+", " ", h)


def is_headword(h: str) -> bool:
    hw = clean_headword(h)
    if not hw or len(hw) > 80 or caps_share(hw.split(",")[0]) < 0.8:
        return False
    return hw not in STOPLIST and hw.replace(".", "") not in STOPLIST


def page_lines(text: str) -> tuple[int | None, list[tuple[int, str]]]:
    """Printed page number and the paragraph lines of one page as (column, line)."""
    printed, col, out, first_in_col = None, 1, [], 0   # first_in_col: running-head lines seen; 2 = body
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        m = _HEADER.match(ln)
        if m:
            printed = printed if printed is not None else printed_number(m.group(1))
            continue
        if _COL.match(ln):
            col = int(ln[5])
            first_in_col = 0
            continue
        # a running head the OCR left at the top of a column: "KLARER", "WESEN)", or set bold with nothing
        # after it ("**SCHWYZ**" above the continued text of the canton article); at most two such lines
        bare_bold = _BARE_BOLD.match(ln)
        if first_in_col < 2 and (bare_bold or (_RUNNING.match(ln) and not ln.startswith("**"))) \
                and len(ln.split()) <= 4:
            if not bare_bold:
                n = printed_number(ln)
                printed = printed if printed is not None else n
            first_in_col += 1
            continue
        first_in_col = 2
        out.append((col, ln))
    return printed, out


def join(prev: str, nxt: str) -> str:
    if prev.endswith("-") and nxt[:1].islower():
        return prev[:-1] + nxt
    return prev + " " + nxt


_SIEHE = re.compile(r"\b[Ss]iehe\s+(?:auch\s+|unter\s+|Art\.\s+)?(?:\*\s*)?([A-ZÄÖÜÆŒ][\wÄÖÜÆŒäöüæœ' \-]+?)(?:[.,;()]|$)")
_GEO = re.compile(r"\b(Gem\.|Gemeinde|Dorf|Pfarrdorf|Weiler|Bez\.|Bezirk|Burg|Burgruine|Schloss|\w*[Kk]loster|Fluss|Bach|Vorstadt|"
                  r"Berg|Pass|See|Alp|Tal|Stadt|Hauptort|Kanton|Kreis|Herrschaft|Landvogtei|Vogtei|Ortschaft)\b|GLS")
_FAM = re.compile(r"geschlecht(?:e|er|es|ern)?\b|\bGe-?\s?schlecht(?:er)?\b|familien?(?:name)?\b|\bMinisterialen?\b|\bDienstmannen\b|"
                  r"\bFreiherren\b|\bFreie Herren\b|\bLandleute\b|\bEdelknechte\b", re.I)
_PLACE_START = re.compile(r"^[\s.,]*(?:\([^()]{0,60}\)[\s.,]*)?\((?:Kte?\.|s\. GLS|S\. GLS)")
# a birth or death with a date, or two life years: "* 21. II. 1858", "† 1528", "von Bormio, 1595-1673," but not "welche 1798-1803 als"
_LIFE = re.compile(r"[*†]\s*(?:ca\.?\s*|um\s+|vor\s+|nach\s+|gegen\s+)?(?:in \w+ )?\d|,\s*1\d{3}\s*-\s*(?:†\s*)?1\d{3}(?=[,.;])")
_OFFICE = re.compile(r"^[\s,.]*(?:\([^()]{0,60}\)[\s,.]*)?(?:(?:oder|gen\.|genannt)\s+[A-ZÄÖÜ]+[\s,.]*)?"
                     r"(Bischof|Erzbischof|Abt|Aebtissin|Äbtissin|König|Königin|Kaiser|Kaiserin|Papst|Magister|Chorherr|Propst|Maler|Goldschmied)\b")
_PARTICLE_ONLY = re.compile(rf"^(?:{_PARTICLE})(?:\s+(?:{_PARTICLE}))?$")


def guess_type(headword: str, text: str) -> tuple[str, str | None]:
    m = re.match(r"^(?:\*\s+)?\*\*.+?\*\*", text)
    body = text[m.end():] if m else text
    # without bold and italics, but with the star of a birth date
    head = re.sub(r"(?<![*\w])\*(?![\s\d*])([^*\n]{1,120}?)(?<!\s)\*(?!\*)", r"\1", body[:400].replace("**", "").replace("_", ""))
    m = _SIEHE.search(head)
    if m and len(body) < 130:
        return "verweis", clean_headword(m.group(1)).upper()
    given = headword.split(",", 1)[1].strip() if "," in headword else ""
    if _PLACE_START.match(head) or re.search(r"\bGLS\b", head[:200]):
        return "geo", None
    life = _LIFE.search(head[:260])
    fam = _FAM.search(head[:160])
    dash = head.find(" — ")
    first = life is not None and (dash < 0 or life.start() < dash)   # the life stands before any list of members
    if first and not (fam and fam.start() < 40) and not re.match(r"^[\s.,]*\d", head):
        return "bio", None
    if fam:
        return "fam", None
    if _OFFICE.match(head):
        return "bio", None
    if given:
        return ("fam" if _PARTICLE_ONLY.match(given) else "bio"), None
    if _GEO.search(head[:160]):
        return "geo", None
    return "tem", None


def lis_flags(keys: list[str]) -> set[int]:
    """Indices outside the longest non-decreasing run of two-letter prefixes (alphabetical order)."""
    pre = [k[:2] for k in keys]
    n = len(pre)
    import bisect
    tails, tails_i, parent = [], [], [-1] * n
    for i, x in enumerate(pre):
        j = bisect.bisect_right(tails, x)
        if j == len(tails):
            tails.append(x)
            tails_i.append(i)
        else:
            tails[j] = x
            tails_i[j] = i
        parent[i] = tails_i[j - 1] if j else -1
    keep, i = set(), tails_i[-1] if tails_i else -1
    while i >= 0:
        keep.add(i)
        i = parent[i]
    return set(range(n)) - keep


# the last page of articles where back matter follows: VII closing word, VIII closing word and systematic register
BODY_END = {7: 825, 8: 215}
ADDENDA = 202   # volume VIII: last-minute additions after this page, out of order by nature
_CONTINUED = re.compile(r"^\s*\(Fortsetzung\.?\)\s*$")
_VOLUME_END = re.compile(r"^(?:ENDE DES\s+)?[A-ZÄÖÜ]{0,8}TEN BANDES\.$")


# "[Fr. GISLER.] **SEEGRÆBEN** (Kt. Zürich": an article whose line break the OCR lost, after the signature of the one before
_OPENING = re.compile(r"(?<=\])[ \t]+(?=\*\*([^*]{2,60})\*\*[ \t]*(?:\S))")


def split_openings(ln: str) -> list[str]:
    out, start = [], 0
    for m in _OPENING.finditer(ln):
        if is_headword(m.group(1)):
            out.append(ln[start:m.start()])
            start = m.end()
    return out + [ln[start:]]


# Sub-headings set like headwords ("DER ALTE ZÜRICHKRIEG" inside BERN) and headwords the OCR misread, checked by
# hand against alphabetical order and running heads: merge|rename|place|topic, volume, pdf page, headword, new headword
CORRECTIONS = HERE / "corrections.tsv"


def corrections(path: Path = CORRECTIONS) -> tuple[set[tuple], dict[tuple, str], dict[tuple, str]]:
    merge, rename, kind = set(), {}, {}
    for ln in path.read_text().splitlines() if path.exists() else []:
        if ln.strip() and not ln.startswith("#"):
            what, v, p, hw, *new = ln.split("\t")
            if what == "merge":
                merge.add((int(v), int(p), hw))
            elif what in ("place", "topic"):
                kind[(int(v), int(p), hw)] = what
            else:
                rename[(int(v), int(p), hw)] = new[0]
    return merge, rename, kind


def _initial(ln: str) -> str | None:
    """First letter of the headword a line opens with."""
    m = _HEAD.match(ln)
    return key(clean_headword(m.group(1)))[:1] or None if m and is_headword(m.group(1)) else None


_PLAIN_HEAD = re.compile(r"^(\*\s+)?([A-ZÄÖÜÆŒÈÉÊËÀÂÇÔ][A-ZÄÖÜÆŒÈÉÊËÀÂÇÔ'\-]{2,}(?:(?:, | )[A-ZÄÖÜÆŒÈÉÊËÀÂÇÔ'\-]{2,})*)(\.(?= )|,(?= )|(?= \())")


_PAGE_HEADS = re.compile(r"^\[HEADER\](.*)$|^\[COL \d\]\n([A-ZÄÖÜÆŒÈÉ ,\d-]{4,40})$", re.M)   # running heads, also stray ones
PLAIN = "\x00"   # marks a headword the OCR did not set bold: dropped again if it falls out of alphabetical order


def unbolded(lines: list[tuple[int, str]], running: str) -> list[tuple[int, str]]:
    """A column in which the OCR wrote no headword bold although articles begin there (II 611: CLAPARÈDE stood inside
    CLANX). A paragraph opening in capitals after the end of another is a headword if its first three letters are
    those of the running head or of a headword on the page, or lie between two of them."""
    heads = [key(clean_headword(m.group(1))) for _, ln in lines if (m := _HEAD.match(ln)) and is_headword(m.group(1))]
    known = sorted({h[:3] for h in heads + [key(w) for w in re.findall(r"[A-ZÄÖÜÆŒÈÉ]{3,}", running)] if len(h) >= 3})
    out = list(lines)
    for col in {c for c, _ in lines}:
        idx = [i for i, (c, _) in enumerate(lines) if c == col]
        bold = {i: key(clean_headword(m.group(1))) for i in idx if (m := _HEAD.match(lines[i][1])) and is_headword(m.group(1))}
        if not known:
            continue
        for i in idx:
            m = _PLAIN_HEAD.match(lines[i][1])
            rest = lines[i][1][m.end():].strip() if m else ""
            if not m or not is_headword(m.group(2)) or re.match(r"(?:KANTON|DIE|DER|DAS|[IVX]+)\b", m.group(2)) \
                    or "MÜNZEN" in m.group(2) or re.fullmatch(r"\([^()]*\)?", rest):   # sub-heading, legend, running head
                continue
            k, before = key(m.group(2))[:3], lines[i - 1][1].rstrip() if i else ""
            if bold:   # a single one among bold headwords (BUXTORF): after a signature and between its neighbours
                full = key(m.group(2))
                lo = next((bold[j] for j in range(i, -1, -1) if j in bold), None)
                hi = next((bold[j] for j in range(i, len(lines)) if j in bold), None)
                fits = bool(lo) and lo < full and lo[:2] == full[:2] and (hi is None or full < hi) \
                    and (before.endswith("]") or re.search(r"Siehe [^.]{2,30}\.$", before))
            else:
                fits = (k in known or known[0] < k < known[-1]) and (i == idx[0] or before.endswith(("]", ".")))
            if fits:
                out[i] = (col, f"{PLAIN}{m.group(1) or ''}**{m.group(2)}{m.group(3)}**{lines[i][1][m.end():]}")
    return out


def letter_change(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Reading order of a page on which a new letter begins. The old letter ends over both columns, the new one
    starts below it over both columns, so the order is left top, right top, left bottom, right bottom — not column
    by column (VII 332: the canton WAADT ran on under the family VYU)."""
    left, right = [x for x in lines if x[0] == 1], [x for x in lines if x[0] == 2]
    li, ri = [_initial(ln) for _, ln in left], [_initial(ln) for _, ln in right]
    olds = [c for c in li + ri if c]
    if not olds:
        return lines
    new = max(olds)
    old = chr(ord(new) - 1)
    if new not in li or old not in ri or any(c not in (old, new) for c in olds):
        return lines
    cut = li.index(new)
    if old in li[cut:]:
        return lines
    last = max(i for i, c in enumerate(ri) if c == old)
    if new in ri[:last]:
        return lines
    j = next((i for i in range(last + 1, len(right)) if right[i][1].strip(" *.") == new.upper() or ri[i] == new
              or right[i - 1][1].rstrip().endswith("]")), len(right))
    bottom = right[j + 1:] if j < len(right) and right[j][1].strip(" *.") == new.upper() else right[j:]
    if cut and left[cut - 1][1].strip(" *.") == new.upper():   # the big initial above the new letter
        left, cut = left[:cut - 1] + left[cut:], cut - 1
    return left[:cut] + right[:j] + left[cut:] + bottom


def fix_oe(arts: list[dict], flagged: set[int]) -> int:
    """HÆNGG between HÖGGER and HŒRBST is HŒNGG: the OCR took the ligature Œ for Æ."""
    n = 0
    for i in sorted(flagged):
        hw = arts[i]["headword"]
        if not re.match(r"^[A-ZÄÖÜ][ÆÄ]", hw):
            continue
        lo = next((key(arts[j]["headword"])[:2] for j in range(i - 1, -1, -1) if j not in flagged), "")
        hi = next((key(arts[j]["headword"])[:2] for j in range(i + 1, len(arts)) if j not in flagged), "zz")
        new = hw[0] + "Ö" + hw[2:].removeprefix("E")
        if lo <= key(new)[:2] <= hi and not lo <= key(hw)[:2] <= hi:
            arts[i]["text"] = arts[i]["text"].replace(hw.split(",")[0], new.split(",")[0], 1)
            arts[i]["headword"] = new
            arts[i]["flags"].append(f"headword-read-as:{hw}")
            n += 1
    return n


def body_start(rows: list[tuple[int, str]]) -> int | None:
    """The PDF page of printed page 1: the page before the first one numbered 2 that the next pages
    continue (3, or 4 after a plate). Title, contents, contributors and abbreviations come before it;
    their lines ("**ZÜRICH:** Dr. phil. Edwin HAUSER, Adjunkt …") are no articles. None if the run
    does not hold the opening pages (a pilot, a single page)."""
    printed = {p: page_lines(t or "")[0] for p, t in rows}
    for p in sorted(printed):
        if printed[p] == 2 and (printed.get(p + 1) == 3 or printed.get(p + 2) == 4):
            return p - 1
    return None


def segment_volume(con: sqlite3.Connection, volume: int, mode: str) -> list[dict]:
    rows = con.execute("SELECT page, text, status FROM pages WHERE volume=? AND mode=? AND status!='pending' "
                       "ORDER BY page", (volume, mode)).fetchall()
    start = body_start([(p, t) for p, t, _ in rows])
    if start is not None:
        rows = [r for r in rows if r[0] >= start]
    if BODY_END.get(volume):
        rows = [r for r in rows if r[0] <= BODY_END[volume]]
    whole = dict(con.execute("SELECT page, text FROM pages WHERE volume=? AND mode='page' AND status='ok'", (volume,)))
    merge, rename, kind = corrections()
    layer = layers(con, volume)   # the text layer, to drop columns the OCR invented (rebuild/check.py)
    arts: list[dict] = []
    cur: dict | None = None
    last_printed, last_pdf = None, None
    prev_pdf = None
    for pdf_page, text, status in rows:
        if prev_pdf is not None and pdf_page != prev_pdf + 1:
            cur = None  # a gap (pilot, missing page): the text at the top belongs to an article we do not have
        prev_pdf = pdf_page
        lay = layer.get(pdf_page, "")
        if mode == "columns" and pdf_page in whole and lay and coverage(text, lay) < READ \
                and coverage(whole[pdf_page], lay) > coverage(text, lay):
            text = whole[pdf_page]   # the reading by columns lost text, the one of the whole page did not
        printed, lines = page_lines(text or "")
        lines = [x for i, x in enumerate(lines) if i == 0 or x != lines[i - 1]]   # a loop of one line
        lines = [(c, part) for c, ln in lines for part in split_openings(ln)]
        if printed == 500 and "KISTENPASS" in (text or "")[:200] and (volume, pdf_page) != (4, 510):
            printed = None      # the running head of the prompt example, copied
        if pdf_page in layer:   # a plate, map or family tree interrupts no article; what the OCR wrote there is dropped
            drop = invented(text, layer[pdf_page])
            lines = [(c, ln) for c, ln in lines if c not in drop]
        if printed is None and last_printed is not None and last_pdf is not None:
            printed = last_printed + (pdf_page - last_pdf)  # plates have no number; text pages count on
        if printed is not None:
            last_printed, last_pdf = printed, pdf_page
        lines = unbolded(lines, " ".join(a or b for a, b in _PAGE_HEADS.findall(text or "")))
        plain = {ln[1:] for _, ln in lines if ln.startswith(PLAIN)}
        lines = letter_change([(c, ln.removeprefix(PLAIN)) for c, ln in lines])
        for i, (col, ln) in enumerate(lines):
            m = _HEAD.match(ln)
            if _VOLUME_END.match(ln) or (m and _CONTINUED.match(m.group(2))):
                continue   # "DRITTEN BANDES."; "**BUNDESSTAAT.** (Fortsetzung.)" is a model's remark
            if m and is_headword(m.group(1)):
                hw = clean_headword(m.group(1))
                sm = _SUFFIX.match(m.group(2)) if "," not in hw else None
                if sm:
                    hw = f"{hw}, {sm.group(1).upper()}"
                if (volume, pdf_page, hw) in merge and cur is not None:   # a sub-heading: the article runs on
                    cur["text"] += "\n" + ln
                    continue
                if (volume, pdf_page, hw) in rename:
                    new = rename[(volume, pdf_page, hw)]
                    ln = ln.replace(hw.split(",")[0], new.split(",")[0], 1)
                    hw = new
                cur = {"volume": volume, "pdf_page": pdf_page, "printed_page": printed, "column": col,
                       "headword": hw, "text": ln, "flags": []}
                if ln in plain:
                    cur["plain"] = True
                arts.append(cur)
                continue
            if cur is None:  # front matter before the first article
                continue
            if m:  # bold but not a headword (stoplist, lower case): keep the text, note it
                cur["flags"].append(f"bold-not-headword:{clean_headword(m.group(1))}")
            if i == 0 or (i > 0 and lines[i - 1][0] != col):
                cur["text"] = join(cur["text"], ln)  # continuation over a page or column break
            else:
                cur["text"] += "\n" + ln
    keys = [key(a["headword"]) for a in arts]
    late = [i for i in sorted(lis_flags(keys), reverse=True)
            if i and arts[i].get("plain") and not (volume == 8 and arts[i]["pdf_page"] > ADDENDA)]
    for i in late:   # a sub-heading after all ("GERICHTSWESEN" in BADEN)
        a = arts.pop(i)
        arts[i - 1]["text"] += "\n" + re.sub(r"^((?:\*\s+)?)\*\*(.+?)\*\*", r"\1\2", a["text"])
        arts[i - 1]["flags"] += a["flags"]
    for a in arts:
        if a.pop("plain", None):
            a["flags"].append("headword-not-bold")
    keys = [key(a["headword"]) for a in arts]
    if fix_oe(arts, lis_flags(keys)):
        keys = [key(a["headword"]) for a in arts]
    for i in lis_flags(keys):
        arts[i]["flags"].append("out-of-order")
    for a in arts:
        a["type"], a["target"] = guess_type(a["headword"], a["text"])
        k = kind.get((volume, a["pdf_page"], a["headword"]))
        if k:
            a["kind"], a["type"] = k, {"place": "geo", "topic": "tem"}[k]
    return arts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages-db", default=str(Path.home() / "hbls_build" / "pages.db"))
    ap.add_argument("--mode", default="columns")
    ap.add_argument("--volume", type=int)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    con = sqlite3.connect(f"file:{a.pages_db}?mode=ro", uri=True)
    vols = [a.volume] if a.volume else range(1, 9)
    n = 0
    with open(a.out, "w") as fh:
        for v in vols:
            for art in segment_volume(con, v, a.mode):
                fh.write(json.dumps(art, ensure_ascii=False) + "\n")
                n += 1
    print(f"{n} articles -> {a.out}")


if __name__ == "__main__":
    main()
