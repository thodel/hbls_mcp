# HBLS ↔ HLS: Verknüpfung und Stichprobe

Schritt 4 des Neubauplans. Code: `rebuild/hls_links.py`, Tests: `test_hls_links.py`. Stand 04.12.2026, gerechnet auf
der neu gebauten Datenbank (`data_version` 2026.12-ocr1). Der erste Lauf vom 26.11.2026 lief noch auf der alten DB
aus der Textebene; seine Zahlen stehen unten daneben.

## Lauf

```bash
HLS_MCP_AUTH='Basic …' python -m rebuild.hls_links --db hbls.db --out hls_links.db --cache hls_cache.db
```

- Eingabe: Kopie der Live-DB `idhefix:/home/tobias/mcp/data/hbls.db` (`articles`, `members`, `branches`; 21'703 Artikel,
  68'588 Mitglieder). Die Live-DB wurde nur gelesen.
- HLS über `https://tei.dh.unibe.ch/mcp/hls/mcp`, ein Aufruf pro 0,5 s, alle Antworten im Cache. Mit dem Cache vom
  26.11. kamen 1'752 Aufrufe dazu (rund eine halbe Stunde). Ein erneuter Lauf braucht kein Netz und dauert 100 Sekunden.
- Ausgabe: `article_links` mit 12'972 Verknüpfungen auf 12'620 HLS-Artikel und `article_link_review` mit 611 Fällen, die
  von Hand entschieden werden müssen (335-mal mehrere gleich gute Kandidaten, 276-mal gleicher Name, anderer Kanton).

| Art | Artikel/Mitglieder | sicher | wahrscheinlich | möglich | zur Prüfung | alt: sicher / wahrsch. / möglich |
|---|---:|---:|---:|---:|---:|---|
| Familie (`fam`) | 10'096 | 1'368 | 402 | 164 | 378 | 774 / 322 / 75 |
| Ort (`geo`) | 4'913 | 1'964 | 40 | 114 | 205 | 998 / 131 / 59 |
| Person, eigener Artikel (`bio`) | 3'212 | 174 | 334 | 53 | – | 80 / 135 / 26 |
| Familienmitglied (`member`) | 68'588 | 5'261 | 2'220 | 878 | 28 | 419 / 413 / 226 |
| **gesamt** | | **8'767** | **2'996** | **1'209** | **611** | **2'271 / 1'001 / 386** (3'658) |

Nicht verknüpft werden 1'706 Verweise («Siehe …») und 1'776 Sachartikel.

## IDs

`hbls_id` ist die Spalte `stable_id` der Datenbank (`articles.stable_id`, `members.stable_id`); das Skript bildet keine
IDs mehr. Damit sind gleichnamige Artikel auf einer Seite (`…-2`), wiederholte Nummern (`#1~2`) und Mitglieder ohne
Nummer (`#u3`) eindeutig. Alle 12'972 IDs der Ausgabe stehen in der Datenbank, jede kommt einmal vor. Ein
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
- **Fehlende Stichwörter in der neuen DB:** Die alten Verknüpfungen zeigen Artikel, die der Neubau verloren oder verlesen
  hat. BUXTORF (II 485), CLAPARÈDE (II 611) und MUTACH (V 233) stecken im vorangehenden Artikel; WEPFER heisst WEPPER,
  REHETOBEL «REHETOBEI»; OSOGNA, MÜLLIGEN, CHESSEL und OBERRÜTI fanden sich in dieser Schreibung auf ihrer Seite nicht.

## Stichprobe vom 04.12.2026: zweimal 50 Fälle von Hand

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

Massgebend ist die frische Stichprobe 2: Die letzte Spalte ist an ihren eigenen Fehlern verbessert und deshalb zu günstig.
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

- **sicher**: in allen Stichproben ohne Fehler (neu 46 von 46 in zwei Stichproben). Kann ohne Durchsicht übernommen werden.
- **wahrscheinlich**: neu 28 von 32 richtig, also etwa 1 Fehler auf 8. Alle vier Fehler betrafen Familien und Orte; die 14
  geprüften Personen und Mitglieder dieser Stufe stimmten.
- **möglich**: etwa jeder siebte Fall ist falsch. Nur mit Durchsicht übernehmen.
- `article_link_review`: mehrere gleich gute Kandidaten (`mehrdeutig`) oder gleicher Name in einem anderen Kanton
  (`prüfen`). Viele HBLS-Artikel behandeln mehrere Familien eines Namens, für die das HLS je einen Artikel hat.

## Offen

- Die Tabelle ist nicht in der Live-DB. Ob und wie sie übernommen wird, ist noch nicht entschieden.
- Wikidata ist noch nicht verknüpft. Der nächste Schritt wäre: HLS-ID → Wikidata über P902 (HLS-ID) per SPARQL,
  ein Aufruf für alle.
