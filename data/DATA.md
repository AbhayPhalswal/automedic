# Data card (owner: Pratham)

`data/clean/records.jsonl` has **520 records**: 469 generic OBD-II codes, plus 51 warning-light sections (WagonR 11, Creta 32, Nexon 8).
The schema is `config.RECORD_FIELDS`. 3 records have `flags`; 9 have `warnings`.

Rebuild it from the repo root, after putting the raw downloads in `data/raw/` as listed below:

```
pip install pandas pymupdf
python data/data_prep.py
pytest tests/test_contract.py
```

## Sources

| Source | Put it at | URL | Licence / terms | What we copy | Downloaded |
|---|---|---|---|---|---|
| dtcdb generic OBD-II codes (todrobbins/dtcdb) | `data/raw/dtcdb/generic.csv` | https://github.com/todrobbins/dtcdb | MIT, (c) 2013 trobbins: use and share with credit | code + title for every row | 2026-12-05 |
| Delaware DMV generic DTC list | `data/raw/delaware/dtc_list.pdf` | https://www.dmv.de.gov/services/Vehicle_Services/dtc_list.pdf | Public government list. Its own note: "for information purposes only and is not intended for use in vehicle repairs". The app should show this. | used only to check dtcdb; disagreements go into `flags` | 2026-12-05 |
| Maruti Suzuki WagonR Owner's Manual (part no. 99011M69R13-74W) | `data/raw/manuals/wagonr.pdf` | https://marutisuzuki.scene7.com/is/content/maruti/WagonR-99011M69R13-74Wpdf (linked from https://www.marutisuzuki.com/arena/car-manuals) | (c) Maruti Suzuki | PDF pages 75–82 only (warning and indicator lights) | 2026-12-05 |
| Hyundai Creta Owner's Manual | `data/raw/manuals/creta.pdf` | https://www.hyundai.com/in/en/connect-to-service/owner-manual | (c) Hyundai Motor India | PDF pages 103–117 only (ch. 4 warning and indicator lights) | 2026-12-05 |
| Tata Nexon Owner's Manual | `data/raw/manuals/nexon.pdf` | https://cars.tatamotors.com/owners-manual | (c) Tata Motors | PDF pages 109–116 only ("Warnings and Indicators" table) | 2026-12-05 |

We use the manuals as short, page-cited quotes for a non-commercial student project, never the whole manual. `licence` in each record says this.
The **Carley guide** (aa1car.com) is personal use only. Nothing from it is in `records.jsonl` or anywhere else in the repo. The build reads it only into `data/raw/processed/`, which is gitignored.

Background, for the problem statement (not in the records): MoRTH notification **G.S.R. 809(E), 9 Nov 2022** (Central Motor Vehicles (Eighteenth Amendment) Rules, 2022). It amends rule 115(19) and sets OBD requirements "as per AIS 137" by manufacture date:
- **OBD Stage I (BS VI), from 1 April 2020:** includes circuit continuity and "distance travelled since MIL (Malfunction indicator lamp) ON".
- **Stage II-A, from 1 April 2023:** adds misfire detection, oxygen sensor monitoring and OBD emission threshold limits.
- **Stage II-B, from 1 April 2025:** adds catalytic converter monitoring.

Official link (often unreachable outside India): https://morth.nic.in/sites/default/files/notifications_document/10-GSR%20809(E)%20dated%209th%20November,%202022%20OBD%202.pdf
Archived copy used (21 Mar 2025): http://web.archive.org/web/20250321194944/https://morth.nic.in/sites/default/files/notifications_document/10-GSR%20809(E)%20dated%209th%20November,%202022%20OBD%202.pdf
Indian rules say "OBD Stage I / II-A / II-B (BS VI)", not "OBD-II". The notification excerpt read does not name the vehicle categories, so don't claim more than "vehicles under rule 115(19)".

## How records.jsonl is built

1. **dtcdb:** skip blank lines and section-title lines; upper-case the codes; keep the section title as the category in `description`.
2. **Glued rows:** dtcdb had 2 rows with two codes stuck together, e.g. "System too Lean (Bank 2)P0175 System too Rich (Bank 2)". These were split, which recovered **P0175** and **P0753**.
3. **Duplicates:** P0109 is listed twice. The second copy carries the P0110 title (a copy error), so the first was kept and the record is flagged. P0576 is an exact duplicate, which was dropped.
4. **Delaware check:** the PDF puts each code on one line and its title on the next. Each dtcdb title was compared with Delaware's (case and punctuation ignored).
5. **Manuals:** the listed pages only. Lines repeated on most pages (running headers and footers) and bare page numbers were removed. Text was split at bold headings, giving one record per section. `page` is the **PDF page number**, not the printed one.
6. **Creta PDF:** its text layer is font-scrambled: each character is stored 29 places off, digits sit at odd Unicode points, and quote marks come out as `ȃ`/`Ȅ`. `creta_text()` decodes all three.
7. **`warnings`:** WARNING/CAUTION/NOTICE boxes, and Nexon's inline "Caution:" lines, are copied word for word; only PDF line breaks are joined, so a few words keep a split hyphen ("oper- ate"). Boxes longer than 500 characters, or starting with a page header, were dropped as layout bleed. Creta warnings are taken only from boxes detected as headings, because its reading order is scrambled.

## Disagreements (dtcdb vs Delaware DMV)

- 468 of 469 codes are in both lists, and every title matches once case and punctuation are ignored.
- **This is not an independent check.** dtcdb's own README lists the Delaware PDF as one of its sources, and both lists have the same P0109 copy error. The match shows the import worked, not that the titles are right. The real reference, SAE J2012, is paid.
- Flagged records: `dtcdb-P0109` (also listed with the P0110 title), `dtcdb-P0576` (exact duplicate in dtcdb), and `dtcdb-P0761`.
- P0761 is "not found in Delaware" only because Delaware has a typo: it prints "P076" then "I Shift Solenoid C…". The flag is left on purpose, so the source error stays visible.

## Known gaps

- **Only generic P0 codes (P0100–P0899).** There are no B, C or U codes and no manufacturer codes (P1xxx), so the bot should decline those as `unknown_code`.
- **P0128 is missing** (coolant thermostat below regulating temperature). It is one of the most common codes, but neither dtcdb nor Delaware lists it, so the bot declines it as `unknown_code`.
- **No P0000–P0099.** Neither list has them, though O2 heater codes like P0030–P0064 are common.
- **`causes` and `steps` are empty for every code.** Neither code list has them, and the only guide that does (Carley) can't be committed. So code answers give the meaning only. An openly licensed troubleshooting source would fix this.
- **Manual records are per section, not per light.** Some records hold two lights. Nexon's warnings are a table, so its records are table rows run together.
- **Warnings were extracted automatically, then checked by eye against the PDFs** (5 Dec). WagonR has 5 records with warnings, Creta 3 and Nexon 1. Two boxes were wrongly attached to a neighbouring item and were removed in `WRONG_WARNINGS`: the airbag warning on WagonR page 77 and the lighting-lever warning on page 82. Two landed on the record after their light and were moved in `MOVE_WARNINGS`: the ESP warning (page 82) and the oil-pressure notice (page 76).
- **Manual editions:** these are the current versions on each maker's site (Dec 2026), and model years may differ from a user's car.
