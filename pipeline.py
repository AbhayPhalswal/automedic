"""AutoMedic RAG pipeline. Owner: Abhay.

    build_index()              records.jsonl -> chunks -> bge-small embeddings -> FAISS (+ BM25 at load)
    retrieve(query, k)         exact OBD-II code lookup first, else BM25 + vector fused by RRF
    answer(query)              {"answer", "sources", "declined", "reason"}  (contract in config.py)

CLI:
    python pipeline.py build                 build index/ from data/clean/records.jsonl
    python pipeline.py ask "What is P0420?"  answer one question
    python pipeline.py tune tests/tune_set.csv   pick the decline thresholds (Abhay's tuning set)

Design notes
- Chunking: each record becomes one text (code, title, description, causes, steps, warnings).
  Texts longer than CHUNK_SIZE_WORDS are split into windows of that size with
  CHUNK_OVERLAP_WORDS overlap; every chunk keeps the record's code and title as a header.
- Declines use the top hit's cosine similarity, not the RRF score (RRF is rank-based, so the
  top hit always scores about 1/61 however relevant it is). An exact code match skips the
  thresholds; a well-formed code that is not in the data is declined, never answered from a
  neighbouring code.
- Safety warnings are the records' `warnings`, copied word for word from the manual of the car
  the user names and put first. Their text is cut out of what the LLM sees, so it can't reword
  them. Manuals of other cars are never used.
- A code question about a named car also cites that car's check-engine-light page, picked by
  rule (_find_mil_pages), since a stored powertrain code is what turns that light on.
- A question about a light on a named car searches only that car's manual; everyday names
  ("battery light") are expanded to the manual's words (QUERY_SYNONYMS), and the page must name
  the light asked about (_names_light) or the question is treated as "ask for the code".
- Sources are built in code from the records. The LLM only writes the explanation and cites [n];
  citations to numbers that don't exist are removed. Without an API key (or if the LLM fails)
  the answer is assembled from the records themselves ("extractive" mode).
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import config

# ------------------------------------------------------------------ text helpers
CODE_RE = re.compile(r"\b([PBCU])[\s-]?([0-3][0-9A-F]{3})\b", re.IGNORECASE)
VEHICLE_RE = {
    "WagonR": re.compile(r"\bwagon\s*-?\s*r\b", re.IGNORECASE),
    "Creta": re.compile(r"\bcreta\b", re.IGNORECASE),
    "Nexon": re.compile(r"\bnexon\b", re.IGNORECASE),
}
TOKEN_RE = re.compile(r"[a-z0-9]+")
# The malfunction indicator lamp (check engine light) comes on for every powertrain code.
MIL_RE = re.compile(r"malfunction\s+indicat|check\s+engine|\bMIL\b", re.IGNORECASE)
LIGHT_RE = re.compile(r"\b(lights?|lamps?|indicators?|tell-?tales?|warning|symbols?|icons?|CEL|MIL)\b", re.IGNORECASE)
# The whole message is a greeting or a thank-you (so a real question is never caught by it).
GREETING_RE = re.compile(r"^\s*(hi+|hello|hey|hiya|namaste|good\s+(morning|afternoon|evening)|"
                         r"(many\s+)?thanks?|thank\s+you|thx|ty)(\s+(there|automedic|a\s+lot|so\s+much))?"
                         r"\s*[!.?]*\s*$", re.IGNORECASE)
THANKS_RE = re.compile(r"\b(thanks?|thank|thx|ty)\b", re.IGNORECASE)
# "no lights on the dashboard": talks about lights, but says none is on.
NO_LIGHT_RE = re.compile(r"\b(no|not\s+any|without\s+any|none\s+of\s+the)\s+(warning\s+)?"
                         r"(lights?|lamps?|indicators?|symbols?)\b"
                         r"(\s+(is\s+|are\s+)?(on|in|at)(\s+the)?\s+(dash(board)?|cluster|instrument\s+\w+))?",
                         re.IGNORECASE)


# Car questions the data can't answer: prices and costs, insurance and loans, servicing schedules,
# "best X" recommendations. Declined by rule (no code in the question; a code is still explained).
OUT_OF_SCOPE_RE = re.compile(
    r"\b(price[sd]?|pricing|costs?|costing|expensive|cheap(est)?|rupees|lakhs?|on[\s-]?road|"
    r"ex[\s-]?showroom|insurance|emi|loan|resale|"
    r"servic(e|ing)\s+(schedule|interval|cost|charges?|due)|"
    r"how\s+often\s+(should|do|must)\s+i\s+(service|change)|"
    r"(best|recommended|good)\s+(engine\s+)?(oil|tyres?|tires?|battery|brand|coolant|car)|"
    r"which\s+(is\s+the\s+)?best)\b", re.IGNORECASE)


def mentions_light(text: str) -> bool:
    """The text is about a warning light that is on (not "no lights on the dashboard")."""
    return bool(LIGHT_RE.search(NO_LIGHT_RE.sub(" ", text or "")))
# What owners call a light -> the words the manuals use. Only used when a car is named, since
# without one only code records are searched and these words would pull in the wrong codes.
QUERY_SYNONYMS = [
    (re.compile(r"\b(check|chk)[\s-]*engine\b|\bengine\s+(warning\s+)?(light|lamp)\b|\bCEL\b|\bMIL\b", re.I),
     "malfunction indicator lamp MIL check engine"),
    (re.compile(r"\b(battery|charging|alternator)\s+(warning\s+)?(light|lamp|telltale)\b", re.I),
     "charging system warning light battery not charging"),
    (re.compile(r"\boil\s+(pressure\s+)?(warning\s+)?(light|lamp)\b", re.I), "low engine oil pressure warning light"),
    (re.compile(r"\b(temp|temperature|coolant|overheat\w*)\s+(warning\s+)?(light|lamp|gauge)\b|\boverheat", re.I),
     "high engine coolant temperature warning light"),
    (re.compile(r"\b(air\s*bag|srs)\s+(warning\s+)?(light|lamp)\b", re.I), "airbag warning light"),
    (re.compile(r"\b(hand\s*brake|parking\s+brake|e-?brake)\s+(warning\s+)?(light|lamp)\b", re.I),
     "parking brake warning light"),
    (re.compile(r"\b(tyre|tire)\s+(pressure\s+)?(warning\s+)?(light|lamp)\b|\btpms\b", re.I),
     "low tyre pressure warning light"),
]
# Words in a light question that don't say which light it is.
GENERIC_LIGHT_WORDS = frozenset("""
    light lights lamp lamps warning warnings indicator indicators telltale tell tale symbol icon sign
    on in my the a an is it its of to car came come comes coming keeps keep stays stay staying still
    blinking blinks blink flashing flashes flash lit up turned what why does do mean means meaning
    dashboard dash showing shows show appeared appears red orange yellow amber green blue cluster
""".split())
TEXT_VERSION = 2  # bump when record_text/chunking changes, so old index/ folders get rebuilt


def find_codes(text: str) -> list[str]:
    """OBD-II codes in the text, normalised ('p 0420', 'P-0420' -> 'P0420'), in order, no repeats."""
    seen: list[str] = []
    for letter, digits in CODE_RE.findall(text or ""):
        code = (letter + digits).upper()
        if code not in seen:
            seen.append(code)
    return seen


def find_vehicle(text: str) -> str:
    """The first of config.VEHICLES named in the text, or ''."""
    hits = [(m.start(), name) for name, rx in VEHICLE_RE.items() if (m := rx.search(text or ""))]
    return min(hits)[1] if hits else ""


def is_manufacturer_specific(code: str) -> bool:
    """P1xxx, P30xx-P33xx, B1/B2, C1/C2, U1/U2 mean different things on different makes."""
    letter, d1, d2 = code[0], code[1], code[2]
    if d1 == "1":
        return True
    if letter == "P" and d1 == "3" and d2 in "0123":
        return True
    return letter in "BCU" and d1 == "2"


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def strip_vehicle(text: str) -> str:
    """The query without car names: the car filters manual pages, it shouldn't drive similarity."""
    for rx in VEHICLE_RE.values():
        text = rx.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def expand_query(query: str) -> str:
    """The query plus the manual's words for any warning light it names by its everyday name."""
    extra = [words for rx, words in QUERY_SYNONYMS if rx.search(query)]
    return " ".join([query, *extra])


def clean_text(text: str) -> str:
    """PDF text made searchable and readable: joins words split over lines, drops soft hyphens
    and line breaks. Never used on warnings, which are quoted exactly as written."""
    text = (text or "").replace("­\n", "").replace("­ ", "").replace("­", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return re.sub(r"\s+", " ", text).strip()


def shorten(text: str, words: int) -> str:
    parts = text.split()
    return text if len(parts) <= words else " ".join(parts[:words]) + " …"


def description_text(rec: dict) -> str:
    """The cleaned description with the warning boxes cut out. Manual descriptions contain the
    page's WARNING/CAUTION text too; it must reach the user only through safety_quotes()."""
    text = clean_text(rec.get("description", ""))
    for w in rec.get("warnings") or []:
        w = clean_text(w)
        for variant in (w, re.sub(r"(\w)- (\w)", r"\1\2", w)):
            for v in (variant, variant.replace("(Continued)", "").strip()):
                if v:
                    text = text.replace(v, " ")
    return re.sub(r"\s+", " ", text).strip()


def record_text(rec: dict, with_warnings: bool = True) -> str:
    """The text that is chunked and embedded. The car name is left out on purpose.

    with_warnings=False is what the LLM sees: warnings are quoted only by safety_quotes(), so the
    LLM never gets the chance to reword them.
    """
    parts = [clean_text(f"{rec['code']} {rec['title']}"), description_text(rec)]
    if rec.get("causes"):
        parts.append("Causes: " + "; ".join(rec["causes"]))
    if rec.get("steps"):
        parts.append("Steps: " + "; ".join(rec["steps"]))
    if with_warnings and rec.get("warnings"):
        parts.append(" ".join(rec["warnings"]))
    return "\n".join(p for p in parts if p)


def chunk_record(rec: dict, size: int = config.CHUNK_SIZE_WORDS,
                 overlap: int = config.CHUNK_OVERLAP_WORDS) -> list[dict]:
    header = clean_text(f"{rec['code']} {rec['title']}")
    words = record_text(rec).split()
    if len(words) <= size:
        windows = [words]
    else:
        step = size - overlap
        windows = [words[i:i + size] for i in range(0, max(len(words) - overlap, 1), step)]
    chunks = []
    for i, win in enumerate(windows):
        text = " ".join(win) if i == 0 else header + "\n" + " ".join(win)
        chunks.append({"chunk_id": f"{rec['id']}#{i}", "record_id": rec["id"], "text": text})
    return chunks


def load_records(path: Path) -> list[dict]:
    recs = []
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rec = json.loads(line)
                rec["code"] = (rec.get("code") or "").upper()
                recs.append(rec)
    return recs


def safety_quotes(rec: dict) -> list[str]:
    """The manual record's `warnings`, word for word. Never generated, and never taken from the
    description: Pratham checked each warnings box against the PDF by eye; other text wasn't."""
    if not rec.get("vehicle"):
        return []
    return [w for w in rec.get("warnings") or [] if w.strip()]


# ------------------------------------------------------------------ embeddings
_EMBEDDER = None


def _embedder():
    global _EMBEDDER
    if _EMBEDDER is None:
        from fastembed import TextEmbedding
        _EMBEDDER = TextEmbedding(model_name=config.EMBED_MODEL,
                                  cache_dir=str(config.ROOT / ".cache" / "fastembed"))
    return _EMBEDDER


def embed(texts: list[str], query: bool = False):
    import numpy as np
    if query:
        texts = [config.QUERY_PREFIX + t for t in texts]
    vecs = np.array(list(_embedder().embed(texts, batch_size=64)), dtype="float32")
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / np.clip(norms, 1e-12, None)


# ------------------------------------------------------------------ index
@dataclass
class Index:
    records: dict[str, dict]
    chunks: list[dict]
    faiss_index: object
    bm25: object
    by_code: dict[str, list[str]] = field(default_factory=dict)
    mil_pages: dict[str, list[str]] = field(default_factory=dict)  # car -> its check-engine-light records


_INDEX: Index | None = None
_PATHS = {"records": None, "index": None}


def configure(records_path: Path | None = None, index_dir: Path | None = None) -> None:
    """Point the pipeline at other files (tests use this). Clears the loaded index."""
    global _INDEX
    _PATHS["records"], _PATHS["index"] = records_path, index_dir
    _INDEX = None


def _records_path() -> Path:
    return Path(_PATHS["records"] or os.environ.get("AUTOMEDIC_RECORDS") or config.RECORDS_PATH)


def _index_dir() -> Path:
    return Path(_PATHS["index"] or os.environ.get("AUTOMEDIC_INDEX") or config.INDEX_DIR)


def _fingerprint(records_path: Path) -> dict:
    digest = hashlib.sha256(records_path.read_bytes()).hexdigest()
    return {"records_sha256": digest, "embed_model": config.EMBED_MODEL,
            "chunk_size_words": config.CHUNK_SIZE_WORDS,
            "chunk_overlap_words": config.CHUNK_OVERLAP_WORDS, "text_version": TEXT_VERSION}


def build_index(records_path: Path | None = None, index_dir: Path | None = None) -> dict:
    """Chunk and embed every record into a FAISS inner-product index. Returns the build stats."""
    import faiss
    records_path = Path(records_path or _records_path())
    index_dir = Path(index_dir or _index_dir())
    if not records_path.exists():
        raise FileNotFoundError(f"{records_path} not found. Pratham's data goes there.")
    records = load_records(records_path)
    chunks = [c for rec in records for c in chunk_record(rec)]
    vecs = embed([c["text"] for c in chunks])
    fx = faiss.IndexFlatIP(vecs.shape[1])
    fx.add(vecs)
    index_dir.mkdir(parents=True, exist_ok=True)
    faiss.write_index(fx, str(index_dir / "faiss.index"))
    with (index_dir / "chunks.jsonl").open("w", encoding="utf-8") as fh:
        for c in chunks:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    with (index_dir / "records.jsonl").open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {**_fingerprint(records_path), "records": len(records), "chunks": len(chunks)}
    (index_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    global _INDEX
    _INDEX = None
    return meta


def _load_index() -> Index:
    """Load index/ once; build it first if it is missing or the records changed."""
    global _INDEX
    if _INDEX is not None:
        return _INDEX
    import faiss
    from rank_bm25 import BM25Okapi
    records_path, index_dir = _records_path(), _index_dir()
    meta_path = index_dir / "meta.json"
    fresh = False
    if meta_path.exists() and records_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        fresh = all(meta.get(k) == v for k, v in _fingerprint(records_path).items())
    if not fresh:
        print(f"[automedic] building index from {records_path} ...", file=sys.stderr)
        build_index(records_path, index_dir)
    records = {r["id"]: r for r in load_records(index_dir / "records.jsonl")}
    chunks = [json.loads(line) for line in (index_dir / "chunks.jsonl").open(encoding="utf-8")]
    by_code: dict[str, list[str]] = {}
    for rid, rec in records.items():
        if rec["code"]:
            by_code.setdefault(rec["code"], []).append(rid)
    _INDEX = Index(records=records, chunks=chunks,
                   faiss_index=faiss.read_index(str(index_dir / "faiss.index")),
                   bm25=BM25Okapi([tokenize(c["text"]) for c in chunks]), by_code=by_code,
                   mil_pages=_find_mil_pages(records))
    return _INDEX


def _find_mil_pages(records: dict[str, dict]) -> dict[str, list[str]]:
    """Each car's malfunction-indicator (check engine light) records, by rule, not similarity.

    A record counts if the light is named in its title or the first 30 words (later mentions are
    usually a neighbouring section bleeding in). Records with warnings come first; at most 2.
    """
    found: dict[str, list[dict]] = {}
    for rec in records.values():
        if rec.get("vehicle"):
            opening = " ".join(clean_text(rec.get("description", "")).split()[:30])
            if MIL_RE.search(rec["title"]) or MIL_RE.search(opening):
                found.setdefault(rec["vehicle"], []).append(rec)
    return {car: [r["id"] for r in sorted(recs, key=lambda r: (not r.get("warnings"), r.get("page") or 0))][:2]
            for car, recs in found.items()}


# ------------------------------------------------------------------ retrieval
def _hit(rec: dict, **extra) -> dict:
    return {**rec, **extra}


def _allowed(rec: dict, vehicle: str) -> bool:
    """Generic records always; manual pages only for the car the user named."""
    return not rec.get("vehicle") or rec["vehicle"] == vehicle


def _hybrid(query: str, vehicle: str, k: int, pool: int = 50, only_manual: bool = False) -> list[dict]:
    """BM25 + vector search over chunks, fused with Reciprocal Rank Fusion, one hit per record."""
    import numpy as np
    idx = _load_index()
    query = strip_vehicle(query) or query
    if vehicle:
        query = expand_query(query)
    qvec = embed([query], query=True)
    n = min(len(idx.chunks), max(pool, k) * 4)
    sims, ids = idx.faiss_index.search(qvec, n)
    cosine_of = {int(i): float(s) for s, i in zip(sims[0], ids[0]) if i >= 0}
    bm = idx.bm25.get_scores(tokenize(query))
    bm_order = [int(i) for i in np.argsort(-bm)[:n] if bm[i] > 0]

    def keep(ci: int) -> bool:
        rec = idx.records[idx.chunks[ci]["record_id"]]
        return _allowed(rec, vehicle) and (not only_manual or bool(rec.get("vehicle")))

    vec_rank = [ci for ci in cosine_of if keep(ci)][:pool]
    bm_rank = [ci for ci in bm_order if keep(ci)][:pool]
    fused: dict[int, float] = {}
    for ranking in (vec_rank, bm_rank):
        for rank, ci in enumerate(ranking, 1):
            fused[ci] = fused.get(ci, 0.0) + 1.0 / (config.RRF_K + rank)
    best: dict[str, dict] = {}
    for ci, score in sorted(fused.items(), key=lambda kv: -kv[1]):
        chunk = idx.chunks[ci]
        rid = chunk["record_id"]
        if rid in best:
            continue
        cos = cosine_of.get(ci)
        if cos is None:  # BM25-only hit: compute its cosine directly
            cos = float(idx.faiss_index.reconstruct(ci) @ qvec[0])
        best[rid] = _hit(idx.records[rid], score=round(score, 5), cosine=round(cos, 4),
                         bm25=round(float(bm[ci]), 3), match="hybrid", text=chunk["text"],
                         chunk_id=chunk["chunk_id"])
        if len(best) == k:
            break
    return list(best.values())


def retrieve(query: str, k: int = config.TOP_K) -> list[dict]:
    """Ranked hits, best first. Each hit is the record plus score, cosine, match, text.

    Exact path: every OBD-II code in the query that exists in the data, score 1.0, then the
    check-engine-light page(s) of the car the user named (if any). Otherwise: hybrid BM25 + vector.
    """
    query = (query or "").strip()
    if not query:
        return []
    idx = _load_index()
    vehicle = find_vehicle(query)
    codes = find_codes(query)
    exact = [_hit(idx.records[rid], score=1.0, cosine=1.0, bm25=0.0, match="exact",
                  text=record_text(idx.records[rid]))
             for code in codes for rid in idx.by_code.get(code, [])
             if _allowed(idx.records[rid], vehicle)]
    if exact:
        if vehicle:
            exact += _manual_for_code(query, vehicle)
        return exact[:max(k, len(codes))]
    # a light on a named car is in that car's manual, not in the code list
    return _hybrid(query, vehicle, k, only_manual=bool(vehicle and mentions_light(query)))


def _manual_for_code(query: str, vehicle: str) -> list[dict]:
    """For a code question about a named car: that car's check-engine-light page(s).

    A stored powertrain code is what turns that light on, so the page is chosen by rule (see
    _find_mil_pages), not by how similar it is to the query. cosine is still the real similarity.
    """
    idx = _load_index()
    rids = idx.mil_pages.get(vehicle, [])
    if not rids:
        return []
    qvec = embed([strip_vehicle(query) or query], query=True)[0]
    cos = {}
    for ci, chunk in enumerate(idx.chunks):
        if chunk["record_id"] in rids:
            sim = float(idx.faiss_index.reconstruct(ci) @ qvec)
            cos[chunk["record_id"]] = max(sim, cos.get(chunk["record_id"], -1.0))
    return [_hit(idx.records[rid], score=0.5, cosine=round(cos.get(rid, 0.0), 4), bm25=0.0,
                 match="manual", text=record_text(idx.records[rid])) for rid in rids]


# ------------------------------------------------------------------ decision
def _light_tokens(text: str) -> list[str]:
    """Tokens for matching light names: "air bag" and "airbag" are the same light (the Creta
    manual writes "Air bag warning light"). Only for the check below; shown text is unchanged."""
    return tokenize(re.sub(r"\bair[\s-]+bag", "airbag", text or "", flags=re.IGNORECASE))


def _light_terms(query: str) -> list[str]:
    """The words of a light question that say which light: 'oil light on my Nexon' -> ['oil']."""
    return [t for t in _light_tokens(strip_vehicle(query)) if t not in GENERIC_LIGHT_WORDS and len(t) > 1]


def _names_light(query: str, rec: dict) -> bool:
    """Does the page name the light asked about? Similarity alone can't tell: a WagonR page about
    ABS scores as high for 'tyre pressure light' as real answers do, and the WagonR pages have no
    tyre pressure light. The query's rarest word (or the rarest word of its synonym) must appear."""
    terms = _light_terms(query)
    if not terms:
        return False
    idf = _load_index().bm25.idf
    rarest = lambda ts: max(ts, key=lambda t: idf.get(t, float("inf")))  # noqa: E731
    wanted = {rarest(terms)}
    for rx, words in QUERY_SYNONYMS:
        if rx.search(query) and (alt := [t for t in _light_tokens(words) if t not in GENERIC_LIGHT_WORDS]):
            wanted.add(rarest(alt))
    tokens = set(_light_tokens(record_text(rec)))
    return any(t in tokens if len(t) <= 4 else any(tok.startswith(t[:6]) for tok in tokens)
               for t in wanted)


def _assess(query: str, hits: list[dict]) -> tuple[list[dict], float, bool, str | None]:
    """(hits to answer from, best cosine, best is a page of the user's manual, forced reason).

    For a light on a named car, only pages that name that light count; if none does, the light
    isn't in the pages we have, so ask for the code rather than answer from a neighbouring page.
    Prices, costs, insurance, servicing schedules and "best X" questions are declined by rule: the
    data has none of that, but naming a car pulls their similarity into the "ask" band.
    """
    if OUT_OF_SCOPE_RE.search(query):
        return [], 0.0, False, "low_confidence"
    if find_vehicle(query) and not find_codes(query) and mentions_light(query):
        hits = [h for h in hits if _names_light(query, h)]
        if not hits:
            return [], 0.0, False, "need_code"
    cos, manual = _features(query, hits)
    return hits, cos, manual, None


def _features(query: str, hits: list[dict]) -> tuple[float, bool]:
    """(best cosine among the hits, whether that hit is a manual page of the car the user named)."""
    if not hits:
        return 0.0, False
    best = max(hits, key=lambda h: h["cosine"])
    vehicle = find_vehicle(query)
    return best["cosine"], bool(vehicle) and best.get("vehicle") == vehicle


def decide(top_cosine: float, top_is_manual: bool, decline_t: float, answer_t: float,
           manual_t: float) -> str | None:
    """For a question with no code in it: None to answer, else the decline reason.

    Below decline_t nothing in the data is close: decline. A manual page of the user's car is
    answered from manual_t up; a generic code from answer_t up. In between, the question is about
    cars but too vague to pin to one record: ask for the code. Shared by answer() and tune().
    """
    if top_cosine < decline_t:
        return "low_confidence"
    if top_cosine >= (manual_t if top_is_manual else answer_t):
        return None
    return "need_code"


def _thresholds() -> tuple[float, float, float]:
    return config.DECLINE_THRESHOLD, config.ANSWER_THRESHOLD, config.MANUAL_THRESHOLD


# ------------------------------------------------------------------ generation
SYSTEM_PROMPT = """You are AutoMedic, a car-diagnostics helper for car owners.
Write the way a calm, friendly mechanic talks to the owner: plain words, short sentences, no jargon the sources don't use.
Answer ONLY from the numbered sources. Put the source number after every sentence, like [1].
Cover, as far as the sources allow: what the code or light means, likely causes, and what to check or fix.
Use plain language and at most 180 words. Use short bullet lists for causes and steps.
Do not add facts, numbers, costs or advice the sources don't contain.
If the sources give no causes or fixes for a code, say so in one short sentence in your own voice, like "My sources only cover what it means, not its causes or fixes." Never supply causes or fixes from general knowledge.
Don't explain what a code's technical terms mean or imply beyond the sources' own words.
Do not write safety warnings; they are added separately from the car's manual.
If the sources don't answer the question, reply with exactly: INSUFFICIENT"""


def _context(hits: list[dict]) -> str:
    blocks = []
    for n, h in enumerate(hits, 1):
        where = (f"{h['vehicle']} owner's manual: " if h.get("vehicle") else "") + h["source"]
        where += f", p. {h['page']}" if h.get("page") else ""
        blocks.append(f"[{n}] ({where})\n{record_text(h, with_warnings=False)}")
    return "\n\n".join(blocks)


def _llm_answer(query: str, hits: list[dict]) -> str | None:
    """The LLM's explanation with [n] citations, or None if no LLM is set up or it failed."""
    provider = os.environ.get("AUTOMEDIC_LLM", config.LLM_PROVIDER)
    if provider != "gemini" or not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        return None
    try:
        from google import genai
        from google.genai import types
        client = genai.Client()
        resp = client.models.generate_content(
            model=config.LLM_MODEL,
            contents=f"Sources:\n{_context(hits)}\n\nQuestion: {query}",
            config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT,
                                               temperature=0.0, max_output_tokens=700),
        )
        return (resp.text or "").strip() or None
    except Exception as exc:  # network, quota, safety block: fall back to quoting the records
        print(f"[automedic] LLM failed, using extractive answer: {exc}", file=sys.stderr)
        return None


def _passage(h: dict, words: int = 120) -> str:
    """The part of a record to show: for a manual page found by search, the chunk that matched
    (long sections cover several lights); otherwise the start of the description. Never the
    warnings, which are shown only as quotes."""
    desc = description_text(h)
    chunk_id = h.get("chunk_id", "")
    if h.get("vehicle") and h.get("match") == "hybrid" and "#" in chunk_id:
        i = int(chunk_id.rsplit("#", 1)[1])
        header_len = len(clean_text(f"{h['code']} {h['title']}").split())
        all_words = record_text(h).split()
        start = i * (config.CHUNK_SIZE_WORDS - config.CHUNK_OVERLAP_WORDS)
        window = all_words[max(start, header_len):min(start + config.CHUNK_SIZE_WORDS,
                                                       header_len + len(desc.split()))]
        if window:
            return ("… " if start > header_len else "") + shorten(" ".join(window), words)
    return shorten(desc, words)


def _extractive_answer(hits: list[dict]) -> str:
    """An answer assembled from the records themselves, every line cited."""
    parts = []
    for n, h in enumerate(hits, 1):
        if h["code"]:
            name = f"{h['code']}: {h['title']}"
        elif h.get("vehicle"):
            # Not the title: a manual page can cover several lights, so its title may name a
            # neighbouring one ("oil light on nexon" is on a page titled "Turn Signal").
            name = f"{h['vehicle']} owner's manual" + (f", p. {h['page']}" if h.get("page") else "")
        else:
            name = h["title"]
        lines = [f"**{name}** [{n}]"]
        passage = _passage(h)
        if passage:
            lines.append(f"{passage} [{n}]")
        if h.get("causes"):
            lines.append("Likely causes:\n" + "\n".join(f"- {c} [{n}]" for c in h["causes"]))
        if h.get("steps"):
            lines.append("What to check or fix:\n" + "\n".join(f"{i}. {s} [{n}]" for i, s in enumerate(h["steps"], 1)))
        if h["code"] and not h.get("causes") and not h.get("steps"):
            lines.append(f"My sources give only the meaning of {h['code']}, not its causes or fixes. [{n}]")
        parts.append("\n\n".join(lines))
    return "\n\n---\n\n".join(parts)


def _clean_citations(text: str, n_sources: int) -> tuple[str, set[int]]:
    """Drop citations to sources that don't exist; return the text and the numbers it cites."""
    cited: set[int] = set()

    def fix(m: re.Match) -> str:
        nums = [int(x) for x in re.findall(r"\d+", m.group(0)) if 1 <= int(x) <= n_sources]
        cited.update(nums)
        return "".join(f"[{x}]" for x in nums)

    return re.sub(r"\[\d+(?:\s*,\s*\d+)*\]", fix, text), cited


def _source(n: int, h: dict) -> dict:
    return {"n": n, "id": h["id"], "code": h["code"], "title": h["title"], "source": h["source"],
            "url": h.get("url", ""), "page": h.get("page"), "vehicle": h.get("vehicle", ""),
            "licence": h.get("licence", "")}


def _declined(reason: str, text: str, **extra) -> dict:
    return {"answer": text, "sources": [], "declined": True, "reason": reason, **extra}


LOW_CONFIDENCE_TEXT = ("Sorry, I can only help with car trouble: OBD-II trouble codes and the warning "
                       "lights of the WagonR, Creta and Nexon. Tell me what your car is doing, which "
                       "light is on, or the code your scanner shows.")
OUT_OF_SCOPE_TEXT = ("Sorry, I can't help with prices, costs, insurance, servicing schedules or "
                     "product recommendations: my sources only cover what trouble codes and the "
                     "warning lights of the WagonR, Creta and Nexon mean. Ask me about a light or a code.")
GREETING_TEXT = ("Hi! I'm AutoMedic. Tell me what your car is doing, which warning light is on, or the "
                 "code your scanner shows (like P0420). I know the warning lights of the WagonR, Creta "
                 "and Nexon.")
THANKS_TEXT = "You're welcome! If another light or code comes up, just ask."

DIAGNOSE_PROMPT = """You are AutoMedic, a friendly car helper chatting with a car owner.
What they have described so far could come from several different faults, so you can't answer yet.
Reply like a calm, friendly mechanic: one short sentence that shows you understood, then at most three short questions, as a bullet list, that would narrow it down.
Ask only about these four things: which car it is (AutoMedic knows the Maruti Suzuki WagonR, Hyundai Creta and Tata Nexon); whether a warning light is on and what it looks like (colour, steady or blinking); what the car is doing and when it happens; and the trouble code from an OBD-II scanner (for example P0420).
Never ask about anything else: not prices, places, model variants, or what they want to buy.
Don't ask about anything they have already told you.
Only ask. Never name possible causes, faulty parts or fixes, and never give advice or safety instructions.
Talk only about their car. At most 80 words."""


def answer(query: str, history: list[dict] | None = None) -> dict:
    """Grounded answer with numbered sources, or a decline with a reason (see config.py).

    history: optional earlier turns of the same chat, oldest first, each
    {"role": "user" | "assistant", "content": str, "reason": str | None}. It is used only right
    after AutoMedic asked follow-up questions (reason need_code): the user's reply is then read
    together with what they said before (see _follow_up_query).
    """
    query = (query or "").strip()
    if not query:
        return _declined("empty_query", "Please type a question, for example: What does P0420 mean?")
    if GREETING_RE.match(query):
        return {"answer": THANKS_TEXT if THANKS_RE.search(query) else GREETING_TEXT, "sources": [],
                "declined": False, "reason": None, "mode": "chat"}
    try:
        return _answer(_follow_up_query(query, history), history=history, said=query)
    except FileNotFoundError as exc:
        return _declined("error", f"The knowledge base isn't ready: {exc}")
    except Exception as exc:  # the app shows this as the error state
        return _declined("error", f"Something went wrong while answering ({type(exc).__name__}). Please try again.")


def _follow_up_query(query: str, history: list[dict] | None) -> str:
    """The text to search on. Unchanged unless AutoMedic's last turn asked follow-up questions.

    Then a reply with a code or a light in it is searched on its own words, plus the car named
    earlier ("P0300" after "my wagonr shakes"); any other reply ("it's a wagonr", "only at idle")
    is joined to the earlier description. A longer reply that is off-topic on its own ("best pizza
    in Delhi") starts afresh, so it is still declined.
    """
    turns = [t for t in (history or []) if isinstance(t, dict)]
    last_bot = next((t for t in reversed(turns) if t.get("role") == "assistant"), None)
    if not last_bot or last_bot.get("reason") != "need_code":
        return query
    earlier: list[str] = []  # what the user said since AutoMedic last gave a real answer
    for t in reversed(turns):
        if t.get("role") == "assistant" and t.get("reason") != "need_code":
            break
        if t.get("role") == "user" and (t.get("content") or "").strip():
            earlier.insert(0, t["content"].strip())
    earlier = earlier[-3:]
    if not earlier:
        return query
    if find_codes(query) or mentions_light(query):
        car = find_vehicle(query) or next((v for t in reversed(earlier) if (v := find_vehicle(t))), "")
        return query if find_vehicle(query) or not car else f"{query} ({car})"
    if not find_vehicle(query) and len(query.split()) > 3:
        _, cos, manual, forced = _assess(query, retrieve(query, k=config.TOP_K))
        if (forced or decide(cos, manual, *_thresholds())) == "low_confidence":
            return query
    # "no lights on the dashboard" says what is NOT there: searching on it finds warning-light
    # pages, so it is left out of the search (the follow-up questions still see it)
    return " ".join([*earlier, NO_LIGHT_RE.sub(" ", query)])


def _ask_questions(search: str, vehicle: str, light_missing: bool,
                   history: list[dict] | None, said: str) -> tuple[str, str]:
    """(follow-up questions that would narrow the problem down, mode). LLM if set up, else rules."""
    text = _llm_questions(search, vehicle, light_missing, history, said)
    if text:
        return text, "llm"
    if light_missing:
        opener = (f"I don't have the page of the {vehicle} owner's manual that covers that light, so "
                  "I can't tell what it means yet. A couple of questions:")
        questions = ["What colour is the light, and is it steady or blinking?",
                     "Is the check engine light on as well?"]
    else:
        opener = "That could come from a few different things. Let me ask a couple of questions to narrow it down:"
        questions = []
        if not vehicle:
            questions.append("Which car is it: WagonR, Creta or Nexon?")
        if mentions_light(search):
            questions.append("Is the light steady or blinking, and what colour is it?")
        elif not any(NO_LIGHT_RE.search(t) for t in [said, *(str(x.get("content") or "")
                                                          for x in history or [] if x.get("role") == "user")]):
            questions.append("Is any warning light on the dashboard? If so, what colour is it, "
                             "and is it steady or blinking?")
        if len(questions) < 2 and not re.search(r"\b(idl|start|accelerat|brak|driv|cold|hot|speed)",
                                                search, re.IGNORECASE):
            questions.append("When does it happen: when starting, at idle, while accelerating, or all the time?")
    questions.append("If you can plug in an OBD-II scanner (any garage has one), what code does it show? "
                     "For example P0420.")
    return opener + "\n\n" + "\n".join(f"- {q}" for q in questions[:3]), "rules"


def _llm_questions(search: str, vehicle: str, light_missing: bool,
                   history: list[dict] | None, said: str) -> str | None:
    provider = os.environ.get("AUTOMEDIC_LLM", config.LLM_PROVIDER)
    if provider != "gemini" or not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        return None
    lines = []
    for t in (history or [])[-6:]:
        who = "Owner" if t.get("role") == "user" else "AutoMedic"
        lines.append(f"{who}: {' '.join(str(t.get('content') or '').split())[:400]}")
    lines.append(f"Owner: {said}")
    known = [f"Car: {vehicle}." if vehicle else "Car: not said yet."]
    if light_missing:
        known.append(f"AutoMedic has the {vehicle} owner's manual, but not a page about the light they "
                     f"asked about. Start with: \"The {vehicle} manual pages I have don't cover that "
                     "light.\" Then ask.")
    try:
        from google import genai
        from google.genai import types
        client = genai.Client()  # keep a reference: the client closes itself when collected
        resp = client.models.generate_content(
            model=config.LLM_MODEL,
            contents="Conversation:\n" + "\n".join(lines) + "\n\n" + " ".join(known),
            config=types.GenerateContentConfig(system_instruction=DIAGNOSE_PROMPT,
                                               temperature=0.2, max_output_tokens=250),
        )
        text = (resp.text or "").strip()
    except Exception as exc:  # network, quota, safety block: fall back to the rule-based questions
        print(f"[automedic] LLM failed, using rule-based questions: {exc}", file=sys.stderr)
        return None
    return text if "?" in text and len(text.split()) <= 120 else None


def _answer(query: str, history: list[dict] | None = None, said: str = "") -> dict:
    vehicle = find_vehicle(query)
    codes = find_codes(query)
    idx = _load_index()
    notes: list[str] = []

    if codes:
        missing = [c for c in codes if c not in idx.by_code]
        for c in missing:
            note = f"I have no data on {c}."
            if is_manufacturer_specific(c):
                note += " It is a manufacturer-specific code, so its meaning depends on the make; check the service manual or a dealer."
            notes.append(note)
        hits = retrieve(query, k=config.TOP_K)
        if not any(h["match"] == "exact" for h in hits):
            known = sorted(idx.by_code)
            cover = (f" My code list has {len(known)} generic codes, {known[0]} to {known[-1]}."
                     if known else "")
            return _declined("unknown_code", " ".join(notes) + cover, confidence=0.0)
        confidence = 1.0
        for h in hits:
            if h["code"] and is_manufacturer_specific(h["code"]):
                notes.append(f"{h['code']} is manufacturer-specific: its meaning can differ between makes.")
    else:
        hits, confidence, top_is_manual, forced = _assess(query, retrieve(query, k=config.TOP_K))
        reason = forced or decide(confidence, top_is_manual, *_thresholds())
        if reason == "low_confidence":
            text = OUT_OF_SCOPE_TEXT if OUT_OF_SCOPE_RE.search(query) else LOW_CONFIDENCE_TEXT
            return _declined(reason, text, confidence=confidence)
        if reason == "need_code":
            text, mode = _ask_questions(query, vehicle, bool(forced and vehicle), history, said or query)
            return _declined(reason, text, confidence=confidence, mode=mode)
        # answer from the hits about as relevant as the best one, best first: the decision was
        # made on that hit, so it must lead (and if it is a page of the user's manual, pages lead)
        hits = [h for h in hits if h["cosine"] >= max(config.DECLINE_THRESHOLD, confidence - 0.05)]
        hits.sort(key=lambda h: (top_is_manual and h.get("vehicle") != vehicle, -h["cosine"]))
        hits = hits[:3]

    # Safety first: word for word from the manual of the car the user named, nothing else.
    safety_lines, safety_cited = [], set()
    for n, h in enumerate(hits, 1):
        if vehicle and h.get("vehicle") == vehicle:
            for q in safety_quotes(h):
                page = f", p. {h['page']}" if h.get("page") else ""
                safety_lines.append(f"> ⚠️ **From the {vehicle} owner's manual{page}:** \"{q}\" [{n}]")
                safety_cited.add(n)

    body = _llm_answer(query, hits)
    mode = "llm"
    if body is None or body.strip() == "INSUFFICIENT":
        if body is not None and not codes and not safety_lines:
            return _declined("low_confidence", LOW_CONFIDENCE_TEXT, confidence=confidence)
        body, mode = _extractive_answer(hits), "extractive"
    body, cited = _clean_citations(body, len(hits))
    if not cited:  # an uncited LLM answer is not grounded: use the records instead
        body, mode = _extractive_answer(hits), "extractive"
        body, cited = _clean_citations(body, len(hits))

    for n, h in enumerate(hits, 1):
        for flag in h.get("flags", []) or []:
            notes.append(f"Sources disagree on {h['code'] or h['title']}: {flag} [{n}]")
            cited.add(n)

    text = "\n\n".join([*safety_lines, body, *[f"_Note: {x}_" for x in notes]]).strip()
    used = sorted(cited | safety_cited)
    return {"answer": text, "sources": [_source(n, hits[n - 1]) for n in used],
            "declined": False, "reason": None, "confidence": round(confidence, 4), "mode": mode}


# ------------------------------------------------------------------ threshold tuning
def tune(csv_path: Path | None = None) -> dict:
    """Pick DECLINE_THRESHOLD and ANSWER_THRESHOLD that best match the test set's expected behaviour.

    Only rows without a code in the query depend on the thresholds. Score = balanced accuracy over
    the three behaviours (answer / decline / ask_code), so a few declines aren't drowned out.
    """
    csv_path = Path(csv_path or config.TEST_SET_PATH)
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("query", "").strip()]
    feats = []
    for r in rows:
        q = r["query"].strip()
        if find_codes(q):
            continue
        _, cos, manual, forced = _assess(q, retrieve(q, k=config.TOP_K))
        feats.append({"query": q, "expected": r["expected"].strip(), "cosine": cos, "manual": manual,
                      "forced": forced})
    # rows settled by rule (a light the car's pages don't name) don't depend on the thresholds,
    # so they are left out of the score: they would only shift the class weights
    tunable = [f for f in feats if not f["forced"]]
    if not tunable:
        raise ValueError("No test rows without a code: nothing to tune.")
    want = {"answer": None, "decline": "low_confidence", "ask_code": "need_code"}
    grid = [round(x / 100, 2) for x in range(40, 100)]
    has_manual = any(f["manual"] for f in tunable)
    scored = []
    for d in grid:
        for a in (x for x in grid if x >= d):
            for m in ((x for x in grid if x >= d) if has_manual else [a]):
                per_class: dict[str, list[int]] = {}
                for f in tunable:
                    ok = decide(f["cosine"], f["manual"], d, a, m) == want.get(f["expected"], "?")
                    per_class.setdefault(f["expected"], []).append(int(ok))
                score = sum(sum(v) / len(v) for v in per_class.values()) / len(per_class)
                # among equally good settings, prefer the one furthest from every query's cosine
                margin = min(min(abs(f["cosine"] - d), abs(f["cosine"] - (m if f["manual"] else a)))
                             for f in tunable)
                scored.append((score, margin, d, a, m))
    score, _, d, a, m = max(scored)
    for f in sorted(feats, key=lambda f: f["cosine"]):
        got = f["forced"] or decide(f["cosine"], f["manual"], d, a, m) or "answer"
        mark = "  " if got == ("answer" if f["expected"] == "answer" else want.get(f["expected"])) else "XX"
        print(f"{mark} {f['cosine']:.3f}  manual={int(f['manual'])}  expected={f['expected']:<8} got={got:<14} {f['query'][:60]}")
    overall = [int((f["forced"] or decide(f["cosine"], f["manual"], d, a, m)) == want.get(f["expected"], "?"))
               for f in feats]
    result = {"DECLINE_THRESHOLD": d, "ANSWER_THRESHOLD": a, "MANUAL_THRESHOLD": m,
              "balanced_accuracy": round(score, 3), "rows_tuned": len(tunable),
              "rows_settled_by_rule": len(feats) - len(tunable),
              "accuracy_all_rows": round(sum(overall) / len(overall), 3)}
    print(json.dumps(result, indent=2))
    print("Copy the three thresholds into config.py.")
    return result


# ------------------------------------------------------------------ CLI
def _main(argv: list[str]) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[1] if len(argv) > 1 else "help"
    if cmd == "build":
        print(json.dumps(build_index(), indent=2))
    elif cmd == "ask":
        print(json.dumps(answer(" ".join(argv[2:])), indent=2, ensure_ascii=False))
    elif cmd == "tune":
        tune(Path(argv[2]) if len(argv) > 2 else None)
    else:
        print(__doc__)


if __name__ == "__main__":
    _main(sys.argv)
