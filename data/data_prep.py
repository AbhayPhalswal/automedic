"""AutoMedic data preparation (owner: Pratham).

Builds data/clean/records.jsonl (schema: config.RECORD_FIELDS) from the raw
downloads in data/raw/ (see data/DATA.md for where to get each one):
  - one record per generic OBD-II code from dtcdb, flagged where the
    Delaware DMV list disagrees
  - one record per section of the WagonR / Creta / Nexon warning-light pages,
    with WARNING/CAUTION/NOTICE boxes and "Caution:" lines copied into "warnings"

Intermediates (codes.csv, docs.jsonl, data_notes.txt) go to data/raw/processed/,
which is gitignored: docs.jsonl also holds the Carley guide text, which is
never committed and never goes into records.jsonl.

Run:  python data/data_prep.py          (from the repo root)
Needs: pandas, pymupdf
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = RAW / "processed"  # intermediates (docs.jsonl holds guide text): under data/raw/, gitignored

DTCDB_CSV = RAW / "dtcdb" / "generic.csv"
DELAWARE_PDF = RAW / "delaware" / "dtc_list.pdf"
CARLEY_PDF = RAW / "carley" / "larrys_guide_to_check_engine_light_diagnostics.pdf"

# Owner's-manual pages. Only the check-engine / warning-light pages are used,
# never the whole manual. `pages` are 1-based PDF page numbers; None = all pages
# in the file (use that when the file is already just the extracted pages).
MANUALS = [
    {
        "file": RAW / "manuals" / "wagonr.pdf",
        "prefix": "wagonr",
        "source": "Maruti Suzuki WagonR owner's manual",
        "title": "Maruti Suzuki WagonR Owner's Manual",
        "source_url": "https://marutisuzuki.scene7.com/is/content/maruti/WagonR-99011M69R13-74Wpdf",
        "pages": list(range(75, 83)),  # ch.2 warning/indicator lights (brake ... ESP)
    },
    {
        "file": RAW / "manuals" / "creta.pdf",
        "prefix": "creta",
        "source": "Hyundai Creta owner's manual",
        "title": "Hyundai Creta Owner's Manual",
        "source_url": "https://www.hyundai.com/in/en/connect-to-service/owner-manual",
        "pages": list(range(103, 118)),  # ch.4 "Warning and indicator lights"
        "decode": True,  # this PDF's text layer is font-shifted, see creta_text()
    },
    {
        "file": RAW / "manuals" / "nexon.pdf",
        "prefix": "nexon",
        "source": "Tata Nexon owner's manual",
        "title": "Tata Nexon Owner's Manual",
        "source_url": "https://cars.tatamotors.com/owners-manual",
        "pages": list(range(109, 117)),  # "Warnings and Indicators" table
    },
]

CARLEY = {
    "file": CARLEY_PDF,
    "prefix": "carley",
    "source": "Carley guide",
    "title": "Larry's Guide to Check Engine Light Diagnostics (Larry Carley, aa1car.com)",
    "source_url": "https://www.aa1car.com/larrys_guide_to_check_engine_light_diagnostics.pdf",
    "pages": None,
}

SYSTEMS = {"P": "powertrain", "B": "body", "C": "chassis", "U": "network"}

# Same pattern rag.find_codes() should use: P/B/C/U then four characters.
CODE_RE = re.compile(r"\b([PBCU][0-3][0-9A-F]{3})\b", re.I)
# Ranges written in the guide, e.g. "P0100 to P0104", "P0420-P0439", "P0300 through P0312"
RANGE_RE = re.compile(
    r"\b([PBCU])([0-3][0-9A-F])(\d\d)\s*(?:to|through|thru|-|–)\s*\1?\2?(\d\d)\b", re.I
)
# "P030X" / "P030x" = cylinder-specific misfire codes
WILDCARD_RE = re.compile(r"\b([PBCU][0-3][0-9A-F]{2})X\b", re.I)


# --------------------------------------------------------------------------- helpers
def normalise_code(raw: str) -> str:
    return re.sub(r"\s+", "", str(raw)).upper()


def clean_text(s: str) -> str:
    s = s.replace("―", '"').replace("‖", '"')  # broken quotes in the Carley PDF
    s = s.replace("", "-")  # Symbol-font bullets
    s = s.replace(" ", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def codes_in(text: str) -> list[str]:
    found = {normalise_code(c) for c in CODE_RE.findall(text)}
    for letter, mid, lo, hi in RANGE_RE.findall(text):
        lo_i, hi_i = int(lo), int(hi)
        if 0 < hi_i - lo_i <= 40:
            found.update(f"{letter.upper()}{mid.upper()}{n:02d}" for n in range(lo_i, hi_i + 1))
    for stem in WILDCARD_RE.findall(text):
        found.update(f"{stem.upper()}{n}" for n in range(0, 10))
    return sorted(found)


# --------------------------------------------------------------------------- codes.csv
def load_dtcdb() -> tuple[pd.DataFrame, list[str]]:
    """Parse dtcdb generic.csv. It has blank lines and section-title lines mixed in."""
    rows, notes, category = [], [], ""
    with DTCDB_CSV.open(encoding="utf-8") as f:
        for i, rec in enumerate(csv.reader(f), start=1):
            if not rec or not "".join(rec).strip():
                continue
            first = rec[0].strip()
            if first.lower() == "dtc":  # header
                continue
            if first.upper().startswith("DTC CODES"):
                category = first.split("–")[-1].split("-", 2)[-1].strip() if "–" in first else first
                continue
            code = normalise_code(first)
            desc = ",".join(rec[1:]).strip()
            if not CODE_RE.fullmatch(code) or not desc:
                notes.append(f"dtcdb line {i}: skipped unparseable row {rec!r}")
                continue
            # dtcdb glues some rows together: "System too Lean (Bank 2)P0175 System too Rich (Bank 2)"
            glued = re.match(r"(.+?)\s*([PBCU][0-3][0-9A-F]{3})\s+(.+)$", desc)
            if glued:
                desc = glued.group(1)
                notes.append(f"dtcdb line {i}: split glued row into {code} '{desc}' and "
                             f"{glued.group(2)} '{glued.group(3)}'")
                rows.append({"code": glued.group(2), "description": glued.group(3),
                             "category": category, "line": i})
            rows.append({"code": code, "description": desc, "category": category, "line": i})
    df = pd.DataFrame(rows)

    # Duplicate codes: keep the first, record the rest (dtcdb has real copy errors,
    # e.g. two rows for P0109 where the second is the P0110 description).
    dup_mask = df.duplicated("code", keep="first")
    for _, r in df[dup_mask].iterrows():
        kept = df[(df.code == r.code) & ~dup_mask].iloc[0]
        notes.append(
            f"dtcdb duplicate {r.code} (line {r.line}): dropped "
            f"'{r.description}', kept '{kept.description}' (line {kept.line})"
        )
    dropped = df[dup_mask].copy()
    df = df[~dup_mask].copy()
    df["note"] = ""
    for _, r in dropped.iterrows():
        df.loc[df.code == r.code, "note"] = f"dtcdb also lists this code as: {r.description}"
    return df, notes


def load_delaware() -> dict[str, str]:
    """Code -> description from the Delaware DMV generic DTC list (if downloaded)."""
    if not DELAWARE_PDF.exists():
        print(f"  ! {DELAWARE_PDF.relative_to(ROOT)} not found: also_in_delaware will be 'unknown'")
        return {}
    out: dict[str, str] = {}
    # The PDF puts the code on one line and its description on the next.
    with pymupdf.open(DELAWARE_PDF) as doc:
        lines = [l.strip() for page in doc for l in page.get_text().splitlines() if l.strip()]
    for code, desc in zip(lines, lines[1:]):
        code = normalise_code(code)
        if CODE_RE.fullmatch(code) and not CODE_RE.fullmatch(normalise_code(desc)):
            if code in out:
                DELAWARE_DUPES.append(f"Delaware duplicate {code}: kept '{out[code]}', dropped '{desc}'")
            else:
                out[code] = desc
    return out


DELAWARE_DUPES: list[str] = []


def norm_desc(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def build_codes() -> pd.DataFrame:
    df, notes = load_dtcdb()
    de = load_delaware()
    df["system"] = df.code.str[0].map(SYSTEMS)
    df["source"] = "dtcdb (todrobbins/dtcdb, generic.csv, MIT)"
    if de:
        df["also_in_delaware"] = df.code.map(lambda c: "yes" if c in de else "no")
        df["delaware_description"] = df.code.map(lambda c: de.get(c, ""))
        mismatch = (df.delaware_description != "") & (
            df.description.map(norm_desc) != df.delaware_description.map(norm_desc)
        )
        df.loc[mismatch, "note"] = (
            df.loc[mismatch, "note"].where(df.loc[mismatch, "note"] == "", df.loc[mismatch, "note"] + "; ")
            + "description differs from Delaware list"
        )
        notes += DELAWARE_DUPES
        only_de = sorted(set(de) - set(df.code))
        notes.append(f"Delaware codes missing from dtcdb (added with source Delaware): {len(only_de)} {only_de}")
        for _, r in df[mismatch].iterrows():
            notes.append(f"mismatch {r.code}: dtcdb '{r.description}' vs Delaware '{r.delaware_description}'")
        if only_de:
            extra = pd.DataFrame({
                "code": only_de,
                "description": [de[c] for c in only_de],
                "category": "",
                "note": "only in Delaware list, not in dtcdb",
            })
            extra["system"] = extra.code.str[0].map(SYSTEMS)
            extra["source"] = "Delaware DMV generic DTC list"
            extra["also_in_delaware"] = "yes"
            extra["delaware_description"] = extra.description
            df = pd.concat([df, extra], ignore_index=True)
    else:
        df["also_in_delaware"] = "unknown"
        df["delaware_description"] = ""

    cols = ["code", "system", "description", "source", "also_in_delaware",
            "category", "delaware_description", "note"]
    df = df[cols].sort_values("code").reset_index(drop=True)
    (OUT / "data_notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")
    return df


# --------------------------------------------------------------------------- docs.jsonl
COPYRIGHT_RE = re.compile(r"copyright|not for redistribution|personal use only", re.I)


CRETA_DIGITS = {chr(0x0238 + i): str((i + 1) % 10) for i in range(10)}  # U+0238..0241 -> 1..9,0


def creta_text(span: dict) -> str:
    """Undo the Creta PDF's font shift: most fonts store each char 29 below its
    real code (\\x03 = space), digits sit at U+0238.., and HYUNDAI_OWNS is an icon font."""
    t, font = span["text"], span["font"]
    if font == "HYUNDAI_OWNS":
        return ""
    if font.endswith(("-Re", "-Bo")) or t == " ":  # these fonts are stored normally
        return t
    t = "".join(chr(ord(c) + 29) if 3 <= ord(c) <= 93 and c != " " else c for c in t)
    t = "".join(CRETA_DIGITS.get(c, c) for c in t).replace("ȉ", "•")
    return t.replace("ȁȂ", "“").replace("ȃ", "“").replace("Ȅ", "”")  # quote marks


def page_lines(page, decode: bool = False) -> list[tuple[str, bool]]:
    """(text, is_heading) for each line. Heading = whole line bold and >= 11 pt."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            if decode:
                for s in line["spans"]:
                    s["text"] = creta_text(s)
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in line["spans"]).strip()
            bold = all(s["flags"] & 16 or re.search(r"Bold|[,-]Bo$", s["font"]) for s in spans)
            size = max(s["size"] for s in spans)
            # Long bold lines are emphasised body text, not headings.
            heading = bold and size >= 10.5 and (len(text) <= 80 or text.upper().startswith("PROBLEM"))
            lines.append((text, heading))
    return lines


def repeated_lines(doc, page_numbers, decode: bool = False) -> set[str]:
    """Lines that appear on more than half the pages = running headers/footers."""
    c = Counter()
    for p in page_numbers:
        c.update({t for t, _ in page_lines(doc[p - 1], decode)})
    limit = max(3, len(page_numbers) // 2)
    return {t for t, n in c.items() if n > limit}


def pdf_to_docs(spec: dict) -> list[dict]:
    path: Path = spec["file"]
    if not path.exists():
        print(f"  ! {path.relative_to(ROOT)} not found: skipped")
        return []
    records = []
    with pymupdf.open(path) as doc:
        pages = spec["pages"] or list(range(1, doc.page_count + 1))
        decode = spec.get("decode", False)
        boiler = repeated_lines(doc, pages, decode)
        section = spec["title"]
        for p in pages:
            lines = page_lines(doc[p - 1], decode)
            parts: list[tuple[str, list[str]]] = [(section, [])]
            i = 0
            while i < len(lines):
                text, is_head = lines[i]
                if text in boiler or re.fullmatch(r"(page\s*)?\d{1,3}", text, re.I):
                    i += 1
                    continue
                if is_head and not COPYRIGHT_RE.search(text):
                    # Join headings that wrap onto a second bold line.
                    head = text
                    while i + 1 < len(lines) and lines[i + 1][1] and len(head) < 120 \
                            and not CODE_RE.match(lines[i + 1][0]):
                        i += 1
                        head += " " + lines[i][0]
                    section = clean_text(head)
                    parts.append((section, []))
                else:
                    parts[-1][1].append(text)
                i += 1
            n = 0
            for sec, body in parts:
                text = clean_text("\n".join(body))
                if len(text) < 40:  # empty or heading-only
                    continue
                n += 1
                records.append({
                    "id": f"{spec['prefix']}-p{p}-s{n}",
                    "source": spec["source"],
                    "title": spec["title"],
                    "section": sec,
                    "page": p,
                    "codes_mentioned": codes_in(sec + "\n" + text),
                    "text": text,
                    "source_url": spec["source_url"],
                })
    return records


def build_docs() -> list[dict]:
    docs = pdf_to_docs(CARLEY)
    for m in MANUALS:
        docs += pdf_to_docs(m)
    return docs


# --------------------------------------------------------------------------- checks
def check(codes: pd.DataFrame, docs: list[dict]) -> None:
    assert codes.code.is_unique, "duplicate codes in codes.csv"
    assert not codes[["code", "system", "description"]].isin(["", None]).any().any(), "empty cells"
    assert codes.code.str.fullmatch(r"[PBCU][0-3][0-9A-F]{3}").all(), "bad code format"
    ids = [d["id"] for d in docs]
    assert len(ids) == len(set(ids)), "duplicate doc ids"
    assert all(d["text"].strip() for d in docs), "empty doc text"

    print("\ncodes.csv")
    print(f"  rows: {len(codes)}  systems: {codes.system.value_counts().to_dict()}")
    print(f"  also_in_delaware: {codes.also_in_delaware.value_counts().to_dict()}")
    print(f"  rows with a note: {(codes.note != '').sum()}")
    print("\ndocs.jsonl")
    print(f"  records: {len(docs)}  by source: {dict(Counter(d['source'] for d in docs))}")
    all_doc_codes = {c for d in docs for c in d["codes_mentioned"]}
    covered = codes.code.isin(all_doc_codes)
    print(f"  distinct codes mentioned in docs: {len(all_doc_codes)}")
    print(f"  codes.csv rows with guide/manual text (-> 'ok'): {covered.sum()}"
          f"  | definition only (-> 'partial'): {(~covered).sum()}")
    print(f"  codes in docs but not in codes.csv: {sorted(all_doc_codes - set(codes.code))[:40]}")

    print("\n10 random rows to check by eye against the source:")
    print(codes.sample(10, random_state=7)[["code", "description"]].to_string(index=False))


# --------------------------------------------------------------------------- records.jsonl (team repo contract)
# Schema = config.RECORD_FIELDS in the automedic repo. The Carley guide is never included.
RECORDS = ROOT / "data" / "clean" / "records.jsonl"
VEHICLE = {"wagonr": "WagonR", "creta": "Creta", "nexon": "Nexon"}
MANUAL_LICENCE = ("Owner's manual, (c) the manufacturer; short excerpts quoted with page "
                  "citation for a non-commercial student project, see data/DATA.md")
# a section name that is only a page header or a box label, not the light's name
WEAK_TITLE = re.compile(r"^(\d+-\d+(\s+BEFORE DRIVING)?|BEFORE DRIVING|Information|NOTICE|WARNING|CAUTION|\(Continued\)"
                        r"|Instrument Cluster|Warning and indicator lights( Information)?|.*Owner's Manual)$", re.I)
MAX_WARNING_CHARS = 500  # longer = PDF reading order bled other text into the box; skip it
# Checked by eye against the PDF: these boxes belong to a neighbouring item on the page, not this light.
WRONG_WARNINGS = ("If AIRBAG warning light does not blink",            # WagonR p77, on the charge-light record
                  "To avoid possible injury, do not oper- ate controls")  # WagonR p82, lighting lever
# Checked by eye: the PDF section split put these boxes on the record after their light.
MOVE_WARNINGS = {"The ESP® systems cannot prevent": "wagonr-manual-p82-s1",  # off the lighting-lever record
                 "• If you operate the engine with this": "wagonr-manual-p76-s1"}  # oil-pressure notice, off "ABS"
INLINE_CAUTION = re.compile(r"^Caution:\s*(.+?\.)\s*$", re.M | re.S)  # Nexon writes "Caution: ..." in the table


def pick_title(section: str, text: str) -> str:
    for cand in [section, *text.splitlines()]:
        cand = re.sub(r"^\d+-\d+\s+", "", cand.strip())  # drop a leading printed page number
        if cand and not WEAK_TITLE.match(cand):
            return cand[:90]
    return section
BOX = re.compile(r"^(WARNING|CAUTION|NOTICE)\s*$", re.M)


def warnings_in(section: str, text: str, split_boxes: bool = True) -> list[str]:
    """WARNING/CAUTION boxes, word for word (only PDF line breaks are joined).
    split_boxes=False: trust only boxes detected as headings (Creta's reading order is scrambled)."""
    join = lambda s: re.sub(r"\s*\n\s*", " ", s).strip()
    if section.upper() in ("WARNING", "CAUTION"):
        bodies = [text]
    elif not split_boxes:
        bodies = []
    else:
        parts = BOX.split(text)  # [before, label, body, label, body, ...]
        bodies = parts[2::2]  # NOTICE boxes too: they say what damage driving on causes
    bodies += INLINE_CAUTION.findall(text)
    return [join(b) for b in bodies if b.strip() and len(b) <= MAX_WARNING_CHARS
            and not re.match(r"\s*(Instrument Cluster|\d+-\d+)\b", b)  # page header = not a box
            and not join(b).startswith(WRONG_WARNINGS)]


def build_records(codes: pd.DataFrame, docs: list[dict]) -> list[dict]:
    recs = []
    for r in codes.itertuples():
        flags = []
        if r.also_in_delaware == "no":
            flags.append("Not found in the Delaware DMV list")
        elif r.delaware_description and norm_desc(r.delaware_description) != norm_desc(r.description):
            flags.append(f"Delaware DMV says: '{r.delaware_description}'")
        if r.note and "only in Delaware" not in r.note:
            flags.append(r.note)
        from_de = r.source.startswith("Delaware")
        recs.append({
            "id": f"{'delaware' if from_de else 'dtcdb'}-{r.code}",
            "code": r.code,
            "title": r.description,
            "description": f"{r.code}: {r.description}. Generic OBD-II {r.system} code"
                           + (f" ({r.category})." if r.category else "."),
            "causes": [], "steps": [],
            "vehicle": "", "page": None,
            "source": "Delaware DMV generic DTC list" if from_de else "dtcdb",
            "url": "https://www.dmv.de.gov/services/Vehicle_Services/dtc_list.pdf" if from_de
                   else "https://github.com/todrobbins/dtcdb",
            "licence": "Public government list (information only, not for repairs)" if from_de else "MIT",
            **({"flags": flags} if flags else {}),
        })
    for d in docs:
        prefix = d["id"].split("-")[0]
        if prefix not in VEHICLE:  # skips the Carley guide
            continue
        title = pick_title(d["section"], d["text"])
        warns = warnings_in(d["section"], d["text"], split_boxes=prefix != "creta")
        recs.append({
            "id": f"{prefix}-manual-p{d['page']}-s{d['id'].rsplit('-s', 1)[1]}",
            "code": "",
            "title": f"{VEHICLE[prefix]}: {title}",
            "description": d["text"],
            "causes": [], "steps": [],
            "vehicle": VEHICLE[prefix],
            "page": d["page"],
            "source": d["title"],
            "url": d["source_url"],
            "licence": MANUAL_LICENCE,
            **({"warnings": warns} if warns else {}),
        })
    by_id = {r["id"]: r for r in recs}
    for r in recs:
        for w in list(r.get("warnings", [])):
            dest = next((d for k, d in MOVE_WARNINGS.items() if w.startswith(k)), None)
            if dest and dest != r["id"]:
                r["warnings"].remove(w)
                by_id[dest].setdefault("warnings", []).append(w)
        if r.get("warnings") == []:
            del r["warnings"]
    return recs


def check_records(recs: list[dict]) -> None:
    """Same checks as tests/test_contract.py::test_records_match_schema in the team repo."""
    types = {"id": str, "code": str, "title": str, "description": str, "causes": list,
             "steps": list, "vehicle": str, "page": (int, type(None)), "source": str,
             "url": str, "licence": str}
    ids = set()
    for r in recs:
        for k, t in types.items():
            assert isinstance(r[k], t), (r["id"], k)
        assert all(isinstance(r.get(k, []), list) for k in ("flags", "warnings")), r["id"]
        assert r["id"] not in ids, r["id"]
        ids.add(r["id"])
        assert r["vehicle"] in ("", *VEHICLE.values()) and r["code"] == r["code"].upper()
        assert "carley" not in (r["source"] + r["url"] + r["description"]).lower(), r["id"]
    c = Counter(r["vehicle"] or r["source"] for r in recs)
    print(f"\nrecords.jsonl: {len(recs)} records {dict(c)}")
    print(f"  with flags: {sum('flags' in r for r in recs)}  with warnings: {sum('warnings' in r for r in recs)}")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    print("building codes.csv ...")
    codes = build_codes()
    codes.to_csv(OUT / "codes.csv", index=False)
    print("building docs.jsonl ...")
    docs = build_docs()
    with (OUT / "docs.jsonl").open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    check(codes, docs)
    recs = build_records(codes, docs)
    check_records(recs)
    RECORDS.parent.mkdir(parents=True, exist_ok=True)
    with RECORDS.open("w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\nwrote {OUT.relative_to(ROOT)}/codes.csv, docs.jsonl, data_notes.txt "
          f"and {RECORDS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
