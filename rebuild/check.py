"""Check the page OCR against the DigiBern text layer (rebuild, between steps 1 and 2).

The full run showed what the pilot on 30 text pages could not: where the image gives it nothing to
read — plates, maps, family trees, blank versos, the picture half of a page — qwen invents text, and
what it invents is the example of its own prompt ("[HEADER] 500 KISTENPASS", "**KISTLER.** Familien
der Kte. Bern und Schwyz.") or a plausible article ("AARBURG, Stadt im Kanton Luzern, an der Reuss").
On a few text pages it drops part of a column or loops.

The text layer of the PDFs is poor text (letter-spaced, "K irch en m u sik") but it is a reading of the
same page. Without spaces and punctuation, the 6-letter sequences of a column read right are almost
all in the text layer of its page; those of an invented column are not. Measured on all 11,000 body
columns (29.11.2026): 96 % share at least 0.9 of their sequences, invented columns share 0.0-0.05, and
between 0.08 and 0.5 lie only maps, family trees and captions. So:

  invented  a column sharing less than half its sequences with the text layer: dropped by the cutter
            (rebuild/segment.py), which lets the article run on across it
  suspect   a body page whose OCR is much shorter or longer than its text layer (< 0.75 or > 1.3), or
            that has text in its text layer but an invented column, or repeats the prompt example:
            read once more at temperature 0.3 (status 'suspect', taken by `ocr run --retry`); what is
            still suspect after that is kept and listed

  python -m rebuild.check            # fills the table `layer`, marks suspect pages, prints the list
"""
from __future__ import annotations

import argparse
import re
import sqlite3

SHARED = 0.5        # share of a column's 6-letter sequences found in the page's text layer
MIN_GRAMS = 20      # a column this short (a line or two) is judged only on a page without text layer
NO_TEXT = 300       # text-layer letters below which a page holds no text
READ = 0.6          # share of the text layer the OCR must hold, or the page is read again as a whole
LOW, HIGH = 0.75, 1.3
FRONT = 20          # front matter (abbreviations in three columns) is not judged
# the prompt's own example, copied where the image gave the model nothing to read
EXAMPLE = re.compile(r"KISTENPASS|Familien der Kte\. Bern und Schwyz|Mitglied der GC 1381|Siehe CLANX")
REFUSAL = re.compile(r"Bild (?:ist )?leer|nicht möglich, (?:die|den) Trans|keine Transkription")
_MARK = re.compile(r"^\[(?:HEADER|COL)[^\n]*$", re.M)


def norm(s: str) -> str:
    """Letters only, lower case, Æ/Œ as ä/ö: what OCR and text layer have in common."""
    return re.sub(r"[^a-zäöüéèàçâêîôû]", "", (s or "").lower().replace("æ", "ä").replace("œ", "ö"))


def grams(s: str) -> set[str]:
    return {s[i:i + 6] for i in range(len(s) - 5)}


def columns(text: str) -> list[str]:
    """The text of [COL 1] and [COL 2], without running heads."""
    parts = re.split(r"^\[COL \d\]\s*$", text or "", flags=re.M)
    cols = parts[1:3] if len(parts) > 1 else [text or ""]
    return [_MARK.sub("", c) for c in (cols + ["", ""])[:2]]


def invented(text: str, layer: str) -> set[int]:
    """The columns (1, 2) of a page whose OCR is not in its text layer `layer` (normalised)."""
    lg = grams(layer)
    out = set()
    for i, c in enumerate(columns(text)):
        g = grams(norm(c))
        if not g or (len(g) < MIN_GRAMS and len(layer) >= NO_TEXT):
            continue
        if len(g & lg) / len(g) < SHARED:
            out.add(i + 1)
    return out


def without_invented(text: str, layer: str) -> str:
    """The page text with the invented columns left out (their [COL n] line stays)."""
    drop, out, col = invented(text, layer), [], 0
    for ln in (text or "").splitlines():
        m = re.match(r"^\[COL (\d)\]\s*$", ln)
        if m:
            col = int(m.group(1))
        elif col in drop:
            continue
        out.append(ln)
    return "\n".join(out)


def coverage(text: str, layer: str) -> float:
    """The share of the page's text layer that the OCR has: how much of the page was read."""
    lg = grams(layer)
    return len(lg & grams(norm(" ".join(columns(text))))) / len(lg) if lg else 1.0


def fill_layer(con: sqlite3.Connection) -> None:
    from .ocr import doc   # pymupdf only here: the cutter imports this module without it
    cols = [r[1] for r in con.execute("PRAGMA table_info(layer)")]
    if cols and "text" not in cols:
        con.execute("DROP TABLE layer")   # the first version counted characters per column
    con.execute("CREATE TABLE IF NOT EXISTS layer (volume INTEGER, page INTEGER, text TEXT, "
                "PRIMARY KEY (volume, page))")
    todo = con.execute("SELECT DISTINCT volume, page FROM pages WHERE (volume, page) NOT IN "
                       "(SELECT volume, page FROM layer)").fetchall()
    for v, p in todo:
        con.execute("INSERT INTO layer VALUES (?,?,?)", (v, p, norm(doc(v)[p - 1].get_text())))
    con.commit()


def layers(con: sqlite3.Connection, volume: int, page: int | None = None) -> dict[int, str]:
    """{pdf_page: normalised text layer}; empty when no check has run (tests, pilot)."""
    try:
        return dict(con.execute("SELECT page, text FROM layer WHERE volume=? AND page=COALESCE(?, page)",
                                (volume, page)).fetchall())
    except sqlite3.OperationalError:
        return {}


def judge(volume: int, page: int, text: str, layer: str) -> tuple[str | None, list[str]]:
    """('suspect' | None, reasons)."""
    if page <= FRONT or len(layer) < NO_TEXT:
        return None, []
    cols = columns(text)
    why = []
    ratio = sum(len(norm(c)) for c in cols) / len(layer)
    if ratio < LOW or ratio > HIGH:
        why.append(f"ocr/layer {ratio:.2f}")
    bad = invented(text, layer)
    if bad and len(layer) >= 1500:
        why.append(f"invented column {sorted(bad)} on a page with text")
    if (volume, page) != (4, 510) and any(EXAMPLE.search(c) or REFUSAL.search(c) for c in cols):
        why.append("prompt example or refusal in the text")
    return ("suspect" if why else None), why


def recut(con: sqlite3.Connection, dry_run: bool) -> list[tuple[int, int]]:
    """Pages the first run cut through their words (gutter from the ink): back to 'pending'."""
    from .ocr import doc, gutter, ink_gutter, words_cut
    out = []
    for v, p, text, layer in con.execute("SELECT p.volume, p.page, p.text, l.text FROM pages p JOIN layer l "
                                         "USING (volume, page) WHERE p.mode='columns' AND p.page>?", (FRONT,)).fetchall():
        if len(layer) < 1500 or coverage(text, layer) >= 0.95:
            continue
        pg = doc(v)[p - 1]
        words = [w for w in pg.get_text("words") if w[1] > pg.rect.height * 0.07 and w[2] - w[0] < pg.rect.width * 0.3]
        old, new = ink_gutter(pg), gutter(pg)
        if abs(old - new) > 8 and words_cut(words, old) > words_cut(words, new) + 5:
            out.append((v, p))
            if not dry_run:
                con.execute("UPDATE pages SET status='pending', attempts=0 WHERE volume=? AND page=? AND mode='columns'", (v, p))
    con.commit()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recut", action="store_true", help="once: queue the pages cut at the wrong gutter")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    from .ocr import DB_PATH, connect
    con = connect(DB_PATH)
    fill_layer(con)
    if a.recut:
        pages = recut(con, a.dry_run)
        return print(len(pages), "pages to read again with the right column cut")
    con.execute("UPDATE pages SET status='ok' WHERE status='plate'")   # left by the first version
    rows = con.execute("SELECT p.volume, p.page, p.status, p.attempts, p.text, l.text FROM pages p "
                       "JOIN layer l USING (volume, page) WHERE p.mode='columns' AND p.status != 'pending'").fetchall()
    n = {"invented": 0, "suspect": 0, "kept": 0}
    for v, p, st, att, text, layer in rows:
        if p > FRONT:
            n["invented"] += len(invented(text, layer))
        verdict, why = judge(v, p, text, layer)
        if verdict == "suspect" and st in ("ok", "suspect"):
            # one more reading at most: attempts 2 now, 3 after the retry
            n["suspect" if att < 3 else "kept"] += 1
            print(v, p, "suspect" if att < 3 else "kept as read", "; ".join(why))
            if not a.dry_run:
                con.execute("UPDATE pages SET status='suspect', attempts=MAX(attempts, 2) "
                            "WHERE volume=? AND page=? AND mode='columns'", (v, p))
    if a.dry_run:
        con.rollback()
    con.commit()
    lost = [(v, p) for v, p, _, _, text, layer in rows
            if p > FRONT and len(layer) >= 1500 and coverage(text, layer) < READ]
    if not a.dry_run:   # read as whole pages by the night run; the cutter takes the fuller reading
        (DB_PATH.parent / "reread_page.txt").write_text("".join(f"{v} {p}\n" for v, p in lost))
    print(len(lost), "pages with text missing, to read as whole pages:", lost)
    print(f"{n['invented']} invented columns (dropped by the cutter), {n['suspect']} pages to read again, "
          f"{n['kept']} suspect pages kept as read")


if __name__ == "__main__":
    main()
