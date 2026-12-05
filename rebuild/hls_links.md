# HBLS ↔ HLS: Verknüpfung und Stichprobe

Schritt 4 des Neubauplans. Code: `rebuild/hls_links.py`, Tests: `test_hls_links.py`. Stand 05.12.2026, gerechnet auf
der neu gebauten Datenbank `2026.12-ocr2`. Zum Vergleich stehen daneben der Lauf auf `2026.12-ocr1` (04.12.) und der erste
Lauf vom 26.11.2026 auf der alten DB aus der Textebene.

## Lauf

```bash
HLS_MCP_AUTH='Basic …' python -m rebuild.hls_links --db hbls.db --out hls_links.db --cache hls_cache.db
```

- Eingabe: Kopie der Live-DB `idhefix:/home/tobias/mcp/data/hbls.db` mit `data_version` 2026.12-ocr2 (`articles`, `members`,
  `branches`; 21'632 Artikel, 69'124 Mitglieder). Die Live-DB wurde nur gelesen.
- HLS über `https://tei.dh.unibe.ch/mcp/hls/mcp`, ein Aufruf pro 0,5 s, alle Antworten im Cache. Für ocr1 kamen zum Cache vom
  26.11. 1'752 Aufrufe dazu, für ocr2 noch 6. Ein erneuter Lauf braucht kaum Netz und dauert etwa 100 Sekunden.
- Ausgabe: `article_links` mit 13'188 Verknüpfungen auf 12'854 HLS-Artikel und `article_link_review` mit 614 Fällen, die
  von Hand entschieden werden müssen (336-mal mehrere gleich gute Kandidaten, 278-mal gleicher Name, anderer Kanton).
  12'895 Verknüpfungen sind gleich wie auf ocr1.

| Art | Artikel/Mitglieder | sicher | wahrscheinlich | möglich | zur Prüfung | ocr1: sicher / wahrsch. / möglich | alt: sicher / wahrsch. / möglich |
|---|---:|---:|---:|---:|---:|---|---|
| Familie (`fam`) | 9'968 | 1'379 | 398 | 163 | 375 | 1'368 / 402 / 164 | 774 / 322 / 75 |
| Ort (`geo`) | 4'910 | 1'969 | 42 | 111 | 207 | 1'964 / 40 / 114 | 998 / 131 / 59 |
| Person, eigener Artikel (`bio`) | 3'530 | 222 | 351 | 61 | – | 174 / 334 / 53 | 80 / 135 / 26 |
| Familienmitglied (`member`) | 69'124 | 5'336 | 2'263 | 893 | 32 | 5'261 / 2'220 / 878 | 419 / 413 / 226 |
| **gesamt** | | **8'906** | **3'054** | **1'228** | **614** | 8'767 / 2'996 / 1'209 (12'972) | 2'271 / 1'001 / 386 (3'658) |

Nicht verknüpft werden 1'732 Verweise («Siehe …») und 1'492 Sachartikel.

## In der Live-DB

Seit 05.12.2026 steht die Stufe «sicher» (8'906 Verknüpfungen) als Tabelle `article_links` in
`idhefix:/home/tobias/mcp/data/hbls.db`, mit der Zeile `hls_links` in `meta`. Vorher wurde die DB nach
`hbls.pre-links-2026-12-05.db` gesichert. Eingespielt mit:

```bash
python -m rebuild.hls_links install hls_links.db hbls.db --levels sicher
```

`install` ersetzt die Tabelle und verweigert, wenn die Verknüpfungen auf einer anderen `data_version` gerechnet sind oder
eine ID im Ziel fehlt. **Nach jedem Neubau** (neue `data_version`) die Verknüpfung neu rechnen und neu einspielen; der
Neubau selbst bringt die Tabelle nicht mit.

## Stichprobe auf ocr2 (05.12.2026): 50 Fälle von Hand

Frisch gezogen (Seed 20261205), geschichtet nach Art und Stufe wie die früheren; das Skript wurde danach nicht mehr geändert.

| Stufe | richtig |
|---|---:|
| sicher | 23 / 23 |
| wahrscheinlich | 13 / 16 |
| möglich | 11 / 11 |
| **gesamt** | **47 / 50 (94 %)** |

Nach Art: Familie 15/18, Ort 12/12, Mitglied 14/14, Person 6/6. Die drei Fehler sind Familien der Stufe «wahrscheinlich»:

| HBLS | HLS | Fehler |
|---|---|---|
| FLORIN (Priester von Ragaz, 1525) | Florin (Bündner Familie) | eine Person ohne Vornamen im Stichwort, als Familie verknüpft |
| LUXEMBOURG-MARTIGUES (François) | Luxembourg-Martigues (Familie) | ebenso: richtige Familie, aber der Artikel handelt von einer Person |
| LANDENBERG oder LANDENBERGER (bürgerlich) | von Landenberg (Ritteradel) | der HBLS-Artikel grenzt sich selbst vom Adelsgeschlecht ab |

Anpassung für ocr2: Seit ocr2 trägt jeder Personenartikel seine Person als Mitglied (`source` = `bio`); das Skript nimmt Vorname
und Lebensdaten von dort, wenn das Stichwort nur den Familiennamen hat. Ein als `bio` typisierter Artikel bleibt eine Person,
auch wenn er «aus einer … Familie» sagt.

## IDs

`hbls_id` ist die Spalte `stable_id` der Datenbank (`articles.stable_id`, `members.stable_id`); das Skript bildet keine
IDs mehr. Damit sind gleichnamige Artikel auf einer Seite (`…-2`), wiederholte Nummern (`#1~2`) und Mitglieder ohne
Nummer (`#u3`) eindeutig. Alle 13'188 IDs der Ausgabe stehen in der Datenbank, jede kommt einmal vor. Ein
Personenartikel wird mit der ID des Artikels verknüpft, seine Mitgliederzeile (`#u1`) für dieselbe Person nicht noch
einmal. Ändern sich bei einem weiteren Neubau Band, Seite oder Stichwort, muss die Tabelle neu gerechnet werden.

## Was sich am Skript geändert hat

- **Text und Stichwort:** Der Artikeltext beginnt jetzt mit dem Stichwort, und das Stichwort enthält Vornamen, Varianten
  und Zusätze («KISSLING, RICHARD», «TATTI, TATTO», «GÖSGEN (NIEDER-)»). Das Skript liest beides auseinander.
- **Artikeltyp:** Grundlage ist `articles.type`. Weil er nur bei rund vier von fünf Goldartikeln stimmt, zählt der
  Artikelanfang mit: «(Kt. …, S. GLS)» ist ein Ort, «NAME, VORNAME» eine Person, auch wenn der Typ anders lautet.
- **Kantone:** Für Familien zählen auch die Kantone der Zweige (`branches`). Was das HLS dem Jura zuordnet, gilt als Bern.
- **Personen:** Statt einer Suche pro Nachname wird die ganze Personenliste geholt (24'169 Personen, 49 Aufrufe). Die Suche
  war bei 200 Treffern abgeschnitten, sodass bei «Meyer» und «Müller» Personen fehlten.
- **HLS-Titel** wie «Meyer ZH, Rosen», «Bucher Familie, AG» oder «Saint-Maurice VD» wurden bisher nie gefunden.

## Warum es nicht mehr Verknüpfungen sind

- **Das HLS-MCP ist kleiner als das HLS.** Es hat nur 2'572 Familien- und 3'867 Ortsartikel.
- **Mitglieder:** Ohne Lebensjahr wird nicht verknüpft, und das HLS hat zu den meisten HBLS-Mitgliedern keinen Artikel.
- **Fehlende Stichwörter in der neuen DB:** Die alten Verknüpfungen zeigten Artikel, die der Neubau verloren oder verlesen
  hatte. In ocr2 sind BUXTORF, CLAPARÈDE und OBERRÜTI wieder da; MUTACH (V 233) steckt weiter im vorangehenden Artikel,
  WEPFER heisst WEPPER, REHETOBEL «REHETOBEI», und OSOGNA, MÜLLIGEN und CHESSEL fehlen unter diesem Stichwort.

## Stichproben auf ocr1 (04.12.2026): zweimal 50 Fälle von Hand

Gezogen wie am 26.11. geschichtet nach Art und Stufe; die schwachen Stufen sind also stärker vertreten als in der Tabelle.
Jede Verknüpfung wurde am HBLS-Text und am HLS-Artikel (Titel, Kanton, Lebensdaten, Lead) geprüft. Nach der ersten
Stichprobe (Seed 20261204) wurde das Skript korrigiert und eine frische gezogen (Seed 777). Aus ihr ergaben sich noch
drei Korrekturen beim Lesen der Kantone.

| Stufe | alt, Lauf 2 | neu, Stichprobe 1 | neu, Stichprobe 2 (frisch) | dieselben Fälle im Schlusslauf |
|---|---:|---:|---:|---:|
| sicher | 24 / 24 | 23 / 23 | **23 / 23** | 25 / 25 |
| wahrscheinlich | 12 / 13 | 14 / 16 | **14 / 16** | 12 / 12 |
| möglich | 5 / 7 | 10 / 11 | **9 / 11** | 9 / 11 |
| **gesamt** | **41 / 44 (93 %)** | **47 / 50 (94 %)** | **46 / 50 (92 %)** | 46 / 48, 2 Fälle neu zur Prüfung |

Massgebend war die frische Stichprobe 2: Die letzte Spalte ist an ihren eigenen Fehlern verbessert und deshalb zu günstig.
Nach Art (Stichprobe 2): Familie 15/18, Ort 11/12, Mitglied 14/14, Person 6/6.

| Stichprobe | HBLS | HLS | Stufe | Fehler | Schlusslauf |
|---|---|---|---|---|---|
| 1 | AFFOLTERN, von (Dienstleute der Schnabelburger) | von Affoltern (Emmental) | wahrscheinlich | andere Familie, das HLS warnt selbst davor | bleibt falsch |
| 1 und 2 | DEGEN, Nachtrag VIII (Max Degen, Zürich) | Degen (SZ) | wahrscheinlich → möglich | andere Familie | bleibt als «möglich» |
| 1 | REBER | Räber (LU) | möglich | gehört zu RÆBER, einem eigenen HBLS-Artikel | kein Link |
| 2 | SINNER (Amt Willisau) | Sinner (Bern) | wahrscheinlich | andere Familie | zur Prüfung |
| 2 | BREMGARTEN (BE) | Bremgarten (AG) | wahrscheinlich | anderer Ort, «Kt. und Amtbez. Bern» nicht gelesen | zur Prüfung |
| 2 | GLUTZ, Nachtrag VIII (Alois Glutz, Olten) | Glutz (Solothurn) | möglich | Zusammenhang nicht belegt, als falsch gezählt | bleibt als «möglich» |

**Korrekturen nach den Stichproben:**
- Ein Artikel, der nur Personen nennt (so die Nachträge in Band VIII), ist ohne Kanton höchstens «möglich».
- Ein ähnlich geschriebener Name wird nicht verknüpft, wenn ein gleich geschriebener HBLS-Artikel denselben HLS-Artikel hat.
- Kurze Verweise mit einem Wort davor («Familien verschiedener Kantone. Siehe ROTH.») zählen als Verweise.
- Kantone in «(Kt. und Amtbez. Bern», «des Amtes Willisau» und «Zürcher Rittergeschlecht» werden erkannt.

**Bekannt und nicht behoben:** In 60 Fällen zeigen zwei Mitglieder desselben Artikels mit gleicher Stufe auf dieselbe
HLS-Person. Meist hat der Neubau die Person doppelt erfasst (AMRHYN #6 und #u4), vereinzelt dürfte eine der beiden falsch sein
(CASTELBERG #27 und #28).

## Stichprobe vom 26.11.2026 (alte DB)

Gezogen geschichtet nach Art und Stufe (Seed 20261126) aus dem ersten Lauf. Jede Verknüpfung wurde am HBLS-Text
und am HLS-Artikel (Titel, Kanton, Lebensdaten, Lead) geprüft.

| Stufe | Lauf 1 richtig | Lauf 2 (nach den Korrekturen) richtig |
|---|---:|---:|
| sicher | 23 / 23 | 24 / 24 |
| wahrscheinlich | 13 / 16 | 12 / 13 |
| möglich | 6 / 11 | 5 / 7 |
| **gesamt** | **42 / 50 (84 %)** | **41 / 44 (93 %)**, 6 Fälle neu zur Prüfung bzw. ohne Link |

Nach Art (Lauf 2): Familie 14/16, Ort 10/11, Mitglied 14/14, Person 6/6.

**Fehler in Lauf 1 und was daraus wurde:**

| Nr. | HBLS | HLS | Fehler | Lauf 2 |
|---|---|---|---|---|
| 9 | ZEHNDER (Einsiedeln) | Zehnder (Gränichen AG) | andere Familie | zur Prüfung (Kanton SZ ≠ AG) |
| 11 | WOLHUSEN (Dienstmannen in Solothurn) | von Wolhusen (Freiherren LU) | andere Familie gleichen Namens | bleibt falsch (wahrscheinlich) |
| 15 | RAUCH (GR) | Rauch (Diessenhofen TG) | andere Familie | zur Prüfung |
| 16 | MASSMÜNSTER (Münchenstein, 18. Jh.) | von Massmünster (Elsässer Adel) | andere Familie | bleibt falsch (möglich, Zeit passt nicht) |
| 17 | GRÜNENFELS (Liestal) | von Grünenfels (Rätischer Adel) | andere Familie | zur Prüfung |
| 27 | FELDBACH (Weiler ZH) | Feldbach (Kloster TG) | Ort ≠ Kloster | kein Link (Kloster über `lexical_class` erkannt) |
| 29 | PIGNIEU (Schams) | Pigniu (Panix, Surselva) | ähnlicher Name, anderer Ort | bleibt falsch (möglich) |
| 30 | ROCHE (La Roche FR) | Roche (VD) | anderer Ort | zur Prüfung |

Ein richtiger Fall fällt in Lauf 2 heraus: TEUFEN (Familien von Schaffhausen und Zürich) ↔ von Teufen (ZH) ist
jetzt zur Prüfung, weil im Artikelkopf nur Schaffhausen erkannt wurde.

**Korrekturen nach der Stichprobe:**
- Gleicher Name, aber anderer Kanton wird nicht mehr als «möglich» verknüpft, sondern geht in `article_link_review`.
- HLS-Ortstitel ohne Zusatz («Feldbach») erhalten den Zusatz aus `lexical_class` (Kloster, Burg, Herrschaft).
- Kantonsnamen werden auch erkannt, wenn ein Wort direkt folgt («Stadt Bern seit»). Ein Ort am Artikelanfang
  zählt ebenfalls («von Einsiedeln.»).
- Mitglieder-IDs: damals im Skript gebildet (`#3.2`, `#x1`). Seit dem Neubau gelten die IDs der Datenbank.

## Lesart der Stufen

- **sicher**: in allen Stichproben ohne Fehler (69 von 69 in den drei Stichproben dieses Neubaus). Kann ohne Durchsicht übernommen werden.
- **wahrscheinlich**: 41 von 48 richtig, also etwa 1 Fehler auf 7. Alle Fehler betrafen Familien und Orte; die 21 geprüften
  Personen und Mitglieder dieser Stufe stimmten.
- **möglich**: 30 von 33 richtig. Nur mit Durchsicht übernehmen.
- `article_link_review`: mehrere gleich gute Kandidaten (`mehrdeutig`) oder gleicher Name in einem anderen Kanton
  (`prüfen`). Viele HBLS-Artikel behandeln mehrere Familien eines Namens, für die das HLS je einen Artikel hat.

## Offen

- Die Server-Werkzeuge zeigen die Verknüpfungen noch nicht an (etwa `hls_id` bei `get_member` und `get_article`).
- Wikidata ist noch nicht verknüpft. Der nächste Schritt wäre: HLS-ID → Wikidata über P902 (HLS-ID) per SPARQL,
  ein Aufruf für alle.
