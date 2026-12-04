"""Extend the stoplist from the "Bibliographische Abkürzungen" pages of the eight volumes.

Each volume opens with a list of abbreviations ("SKL = Schweizerisches Künstler-Lexikon"). Every siglum
of that list that is written in capitals is a word the cutter must never take for a headword. The list
pages are found in the page OCR by their title before the first article of the volume.

Some sigla are also words of the lexicon: BERN, ZÜRICH, URI, ZUG stand for the cantonal archives in the
list and are articles in the body; AU is a place. A siglum that opens a bold paragraph with text after it
on a body page ("**ZUG** (franz. Zoug. S. *GLS*). Stadt und Kanton …") is such a headword and stays off
the stoplist. Measured 29.11.2026: every one of the 13 sigla that blocked a bold paragraph opened a real
article; the sigla in running text are set in italics and never reach the cutter.

  python -m rebuild.abbrev            # prints the sigla and writes them to $HBLS_BUILD/stoplist_extra.txt
"""
from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path

from .segment import EXTRA_STOPLIST, STOPLIST

_ENTRY = re.compile(r"^\*{0,2}([A-ZÄÖÜ][A-Za-zÄÖÜäöü.]{1,12}?)\*{0,2}\s*(?:=|\s—\s|:)\s", re.M)


def sigla(con: sqlite3.Connection, mode: str = "columns") -> set[str]:
    out: set[str] = set()
    for v in range(1, 9):
        for (text,) in con.execute("SELECT text FROM pages WHERE volume=? AND page<=20 AND mode=? AND status='ok'",
                                   (v, mode)):
            if "ABKÜRZUNGEN" not in (text or "").upper():
                continue
            for m in _ENTRY.finditer(text):
                s = m.group(1).rstrip(".")
                letters = [c for c in s if c.isalpha()]
                if len(letters) >= 2 and sum(c.isupper() for c in letters) / len(letters) >= 0.6:
                    out.add(s)
    return out


_BOLD_START = re.compile(r"^(?:\*\s+)?\*\*(.+?)\*\*(.*)$", re.M)


def body_headwords(con: sqlite3.Connection, mode: str = "columns") -> set[str]:
    """Words that open a bold paragraph with text after it on a body page."""
    out: set[str] = set()
    for (text,) in con.execute("SELECT text FROM pages WHERE page>20 AND mode=? AND status!='pending'", (mode,)):
        for m in _BOLD_START.finditer(text or ""):
            if m.group(2).strip():
                out.add(m.group(1).strip().rstrip(".").split(",")[0].split(" (")[0].strip())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages-db", default=str(Path.home() / "hbls_build" / "pages.db"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    con = sqlite3.connect(f"file:{a.pages_db}?mode=ro", uri=True)
    seed = STOPLIST - set(EXTRA_STOPLIST.read_text().split() if EXTRA_STOPLIST.exists() else [])
    found = sigla(con) - seed
    words = found & body_headwords(con)
    new = sorted(found - words)
    print(len(new), "sigla:", " ".join(new))
    print(len(words), "kept as headwords (they open articles in the body):", " ".join(sorted(words)))
    if not a.dry_run:   # written afresh, so a run never keeps what an earlier one got wrong
        EXTRA_STOPLIST.write_text("".join(f"{s}\n" for s in new))


if __name__ == "__main__":
    main()
