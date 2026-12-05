# HBLS rebuild from the scans

The database served until now was cut from the DigiBern text layer of the eight PDFs: letter-spaced
names ("P e t e r"), articles hidden inside others (HALLER inside HALLENBARTER), literature sigla
taken for headwords (SKL, SZGL …), articles cut at page breaks, and family articles without their
members (2,623 of 4,330). This folder rebuilds it from the page images.

| Step | Module | What |
|---|---|---|
| 0 | `gold/`, `evaluate.py` | 30 pages transcribed from the images; CER, headword F1, member F1 |
| 1 | `ocr.py` | page OCR, qwen3.8-27b on GPUStack, each column at 300 dpi, markup for headwords and members |
| 1b | `check.py` | OCR against the PDF text layer: invented columns dropped, suspect pages read again |
| 2 | `segment.py`, `abbrev.py`, `stoplist.txt` | cut into articles over columns and pages; sigla never open an article |
| 3 | `members.py`, `structure.py` | members by rule; branches, members, offices, kinship by qwen (JSON schema), checked by rules |
| 4–5 | `build.py` | the database: server schema plus stable ids, branches, offices, data version |
| — | `night_run.sh` | runs 1–5 by night (23–07) on idhefix, resumable |

Data and runs live on idhefix in `~/hbls_build/` (PDFs, `pages.db`, `structure.db`, `articles.jsonl`,
`hbls.staging.db`, logs). Nothing here touches the live database.

## Gold standard and measurements

30 pages: KISTLER (IV 510), HALLENBARTER–HALLWIL (IV 68–72), ERLACH (III 68–69), HÜNENBERG (IV 317–318),
DIESBACH (II 731), the bibliographic abbreviations (I 11), a page of place articles (I 14), and 17 pages
drawn at random. 148 articles start on them, 400 family members are printed on them (79 family
articles), and 59,303 characters are transcribed for the CER. See `gold/README.md`.

Measured 26.11.2026 (`python -m rebuild.evaluate`):

| | live database (text layer) | pilot: OCR + cut + qwen structure |
|---|---|---|
| CER, 29 pages without the 3-column abbreviation page | 6.69 % | **0.87 %** |
| CER, all 30 pages | 8.98 % | 1.95 % |
| Headword P / R / F1 | 0.86 / 0.60 / 0.71 | **0.98 / 0.98 / 0.98** |
| Member P / R / F1 (forename) | 0.71 / 0.25 / 0.37 | **0.92 / 0.93 / 0.93** |
| Member F1 with number | 0.37 | 0.92 |
| Matched members with both years right | 39 % | **97 %** |

Variants tried in the pilot (column OCR only, without cutting): whole page at 200 dpi, as ssrq_print does:
CER 1.19 %, headword F1 0.81; each column at 300 dpi: CER 0.96 %, headword F1 0.88 (prompt h2) and 0.98
after the prompt said that Æ/Œ in capitals are Ä/Ö (h4). Members by rule alone, without qwen: F1 0.80
(precision 0.95, recall 0.70); qwen lifts recall to 0.93 and the years from 58 % to 97 %.

The live figures are what the old cut delivers; the CER of the live database is measured on the text
layer it was cut from. Headwords are compared by lemma (the headword up to a comma or bracket), because
print, gold and OCR draw the end of "STEINMAUR (HERREN VON)" differently.

Known limits: the abbreviation pages are set in three columns and the OCR cuts them in two (CER 30 % on
I 11); the gold counts as members everyone printed in small capitals, including parents named in passing,
and takes bracketed years "(1421-1462)" as life dates where the print does not say otherwise.

Full run (29.11.2026, 5,777 pages, 14 left truncated after the retries and cut with what they hold): the
sigla read from the abbreviation lists include BERN, ZÜRICH, URI, ZUG and the other cantons (there they
stand for the state archives) and AU; on the stoplist they had removed the canton articles. A siglum that
opens a bold paragraph with text in the body now stays a headword (`abbrev.py`). Running heads the OCR set
in bold at the top of a column ("**SCHWYZ**" above the continued text) and the front matter before
printed page 1 (contributors listed by canton) no longer open articles (`segment.py`). The gold figures are
unchanged (headword F1 0.98); one real article is lost to the running-head rule, CHATEAU D'ŒX (II 566),
whose bracket the OCR dropped.

Invented text (found 01.12.2026, `check.py`): on plates, maps, family trees and blank pages qwen wrote text
that is not printed — mostly the example of its own prompt ("[HEADER] 500 KISTENPASS", "**KISTLER.**
Familien der Kte. Bern und Schwyz.", a false bold KISTLER on 17 pages) or plausible articles
("AARBURG, Stadt im Kanton Luzern, an der Reuss"). The gold pages are all text pages and could not show
it. Each OCR column is now compared with the text layer of its page by shared 6-letter sequences: read
columns share 0.9 and more, invented ones 0.0–0.05, maps and captions 0.08–0.5. Columns below 0.5 are
dropped (176 of about 11,000); 53 pages whose length disagrees with the text
layer are read once more. Gold figures unchanged.

First staging build (02.12.2026) and what checking it showed, all invisible on the gold pages:
- 628 article ids are shared by namesakes on one page (ABT, ABT). The qwen results were stored by id, so
  228 articles carried a namesake's members. They are now stored and looked up by the hash of the text.
- Places and cantons (LUZERN, SOLOTHURN, WALLIS) became families because their lists of mayors look like
  members. An article that cites the *GLS* in its first 200 characters is a place and has no members.
- The second reading of II 450 looped ("**BUNDESSTAAT.** (Fortsetzung.)", 253 articles); repeated lines
  and such remarks open no article. The closing words of VII and VIII and the register of VIII are cut.
- Articles whose answer did not fit (REDING, STEIGER, SCHMID) are asked again in halves.

| staging, 30 gold pages | 02.12. 03:00 | after the corrections |
|---|---|---|
| Headword F1 | 0.98 | 0.98 |
| Member P / R / F1 | 0.92 / 0.93 / 0.93 | **0.96 / 0.93 / 0.95** |
| Both life years right | 96 % | 96 % |

Second check (03.12.2026), against the live database and the word boxes of the text layer:
- On 299 pages the two columns had been cut beside the gutter, through the words (VI 254: SCHONGAU lost, an
  article "UER"). The gutter was the emptiest strip of ink; it now comes from the word boxes of the text layer.
  These pages are read again, and a new reading replaces the old one only if it holds more of the text layer.
- 4,983 member ids stood for several persons, because numbering starts again in each branch (HALLER#1 four
  times). Repeats are now `#1~2`, `#1~3`. `hls_links.py` reads the ids from the
  database (13,188 links to the HLS on 2026.12-ocr2, see `hls_links.md`).
- An article whose line break the OCR lost after the signature before it (SEEGRÆBEN) is cut.

Third check (04.12.2026), after going live, through the questions of the Swiss History Bot:
- Sub-headings set like headwords had split the long articles: 286,000 characters of BERN stood under "DER ALTE
  ZÜRICHKRIEG". `corrections.tsv` lists them (checked against alphabetical order and the running heads), with
  misread headwords (GARTEN -> WEINGARTEN) and the cantons and subjects that are no families.
- Where a new letter begins, the old one ends above it over both columns. Read column by column, the canton WAADT
  (195,000 characters) ran on under the family VYU. 27 such pages are put in order (`segment.letter_change`).
- HÆNGG between HÖGGER and HÖRBST is HÖNGG: 24 headwords with Œ read as Æ are put right by the alphabet.
- `build.py --ids-from` keeps the numeric ids of an earlier build.
- The type of an article was right for 120 of 146 gold articles: the rules had stripped the star of the birth date
  ("* 21. II. 1858") with the italics. Now 140 of 146 (the rules were written with these articles in view; a random
  sample of 45 changed types was right throughout).
- In a few columns the OCR set no headword bold (II 611 CLAPARÈDE, II 485 BUXTORF, many pages of VIII): 70 or so
  articles had been part of the one before. They are cut where the alphabet confirms them (`segment.unbolded`).
- I 86, VII 176 and VII 424 are complete: the first shows a printed indulgence whose Latin text is in the text layer,
  the other two are taken from the whole-page reading. VI 689 is a map.
