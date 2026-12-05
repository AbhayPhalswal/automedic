"""Shared settings and contracts for AutoMedic.

Everyone reads this file; change a contract here only after telling the team,
because pipeline.py, app.py and tests/evaluate.py all depend on it.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# ---------------------------------------------------------------- paths
DATA_DIR = ROOT / "data"
RECORDS_PATH = DATA_DIR / "clean" / "records.jsonl"   # Pratham's output, committed
INDEX_DIR = ROOT / "index"                            # built by build_index(), gitignored
TEST_SET_PATH = ROOT / "tests" / "test_set.csv"      # Harsha's test set

# ------------------------------------------------------- data contract
# One JSON object per line in data/clean/records.jsonl.
RECORD_FIELDS = {
    "id": str,           # unique, stable, e.g. "dtcdb-P0420", "creta-manual-p142-oil-pressure"
    "code": str,         # OBD-II code in upper case, e.g. "P0420"; "" for warning-light pages
    "title": str,        # short name, e.g. "Catalyst System Efficiency Below Threshold (Bank 1)"
    "description": str,  # what it means, plain text
    "causes": list,      # list[str], may be empty
    "steps": list,       # list[str], diagnosis/fix steps, may be empty
    "vehicle": str,      # "" for generic codes, else exactly one of VEHICLES
    "page": (int, type(None)),  # manual page number, None for web lists
    "source": str,       # e.g. "dtcdb", "Hyundai Creta Owner's Manual (2024)"
    "url": str,          # where the record came from
    "licence": str,      # e.g. "MIT", or the manual's terms; see data/DATA.md
}
# Optional fields:
#   "flags":    list[str]  disagreements, e.g. "Delaware DMV title: 'Catalyst Efficiency Below Threshold'"
#   "warnings": list[str]  WARNING/CAUTION text copied word for word from a manual page
OPTIONAL_RECORD_FIELDS = {"flags": list, "warnings": list}
VEHICLES = ["WagonR", "Creta", "Nexon"]

# ----------------------------------------------------- answer contract
# pipeline.answer(query) -> {"answer": str, "sources": list[dict], "declined": bool, "reason": str | None}
# Optional: pipeline.answer(query, history=[{"role": "user" | "assistant", "content": str,
# "reason": str | None}, ...]), the chat so far, oldest first. Same return shape. After a
# need_code reply (follow-up questions), the next message is read together with the earlier ones.
# Each source: {"n", "id", "code", "title", "source", "url", "page", "vehicle", "licence"}
# "n" is the number used for [n] citations in the answer text.
# Extra keys may appear (e.g. "confidence", "mode"); the four above are always there.
DECLINE_REASONS = {
    "empty_query":    "The question was empty.",
    "need_code":      "Symptoms alone match several codes; ask the user for the OBD-II code.",
    "unknown_code":   "A well-formed code that is not in our data.",
    "low_confidence": "Nothing in the data is close enough to the question.",
    "error":          "Something failed (index missing, etc.). The answer text says what.",
}
# need_code counts as declined=True: the bot does not answer, it asks for the code.

# --------------------------------------------------- test set contract
# tests/test_set.csv columns:
#   id               q01, q02, ...
#   query            what the user types
#   expected         answer | decline | ask_code
#   expected_reason  one of DECLINE_REASONS, empty when expected=answer
#   relevant_ids     record ids or codes that should be retrieved, ";"-separated, empty for declines
#   vehicle          WagonR | Creta | Nexon | empty
#   reference        key facts a correct answer must contain (short)
#   notes            free text
TEST_SET_COLUMNS = ["id", "query", "expected", "expected_reason", "relevant_ids",
                    "vehicle", "reference", "notes"]

# --------------------------------------------- retrieval (Abhay owns)
EMBED_MODEL = "BAAI/bge-small-en-v1.5"   # free, 384-dim, runs on CPU via fastembed
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
CHUNK_SIZE_WORDS = 120      # ~160 tokens. Chosen on the real data: long manual sections cover several
CHUNK_OVERLAP_WORDS = 30    # lights, and 120/30 put the right page first for 15/16 light questions (200/40: 13/16)
TOP_K = 5
RRF_K = 60                  # Reciprocal Rank Fusion constant (Cormack et al., 2009)

# Decline thresholds on the best hit's cosine similarity (not on the RRF score,
# which is rank-based). Only questions without an OBD-II code use them.
# Tuned on the real records with `python pipeline.py tune tests/tune_set.csv`: 42 questions, 35
# decided by these thresholds (balanced accuracy 0.867), 7 by the light-name rule; 39/42 right.
# After the post-evaluation fixes (price/cost/service rule, "air bag"), tune picks the same three
# values: 33 rows decided by thresholds (balanced accuracy 1.0), 9 by rules; 41/42 right.
# Tuned on Abhay's own set, not on Harsha's test_set.csv, so the evaluation on test_set.csv
# stays a held-out check. The tuning-set figures are in-sample: they also chose chunk size.
DECLINE_THRESHOLD = 0.58    # below this: decline (low_confidence)
ANSWER_THRESHOLD = 0.80     # generic code record at or above this: answer; between: ask for the code
MANUAL_THRESHOLD = 0.67     # manual page of the user's car at or above this: answer

# ------------------------------------------------- generation (Abhay owns)
# "gemini" uses GEMINI_API_KEY from the environment; with no key, or with
# AUTOMEDIC_LLM=extractive, answers are assembled from the records themselves.
LLM_PROVIDER = "gemini"
LLM_MODEL = "gemini-3.1-flash-lite"   # cheapest Gemini text model open to new keys ($0.25 / $1.50 per 1M tokens, Dec 2026)
