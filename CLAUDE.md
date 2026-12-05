# AutoMedic: read this first

AutoMedic is a group RAG chatbot (Origins of AI end-term). It explains OBD-II trouble codes, their
causes and fixes, cites its sources, and declines what the data can't support.

## Before doing anything: ask who the user is

Ask: "Which teammate are you: Abhay, Pratham, Nikhil or Harsha?" Then do **only that person's
role** below. Don't edit files that belong to someone else. If their work needs a change in
another person's file or in a shared contract (`config.py`), stop and tell the user who to ask.

## Roles (all times IST, 5 Dec 2026)

| Who | Owns | Delivers | Due |
|---|---|---|---|
| **Abhay** | `pipeline.py`, the retrieval/generation settings in `config.py` | `build_index()`, `retrieve()`, `answer()`, threshold tuning | 5:30 PM |
| **Pratham** | `data/` | `data/clean/records.jsonl` and `data/DATA.md` (details below) | 2:30 PM |
| **Nikhil** | `app.py` | Streamlit app calling `pipeline.answer(query)` | 3:30 PM |
| **Harsha** | `tests/test_set.csv`, `tests/evaluate.py` | test set, evaluation, failure analysis, 5-minute deck outline | 3:30 PM |

### Pratham: data
- `data/clean/records.jsonl`, one record per line with the fields in `config.RECORD_FIELDS`:
  `id, code, title, description, causes, steps, vehicle, page, source, url, licence`.
- Codes come from the **dtcdb** code list (MIT licence), checked against the **Delaware DMV** list.
  Where they disagree, keep the dtcdb record and add `"flags": ["Delaware DMV says: ..."]`.
- Warning-light pages from the **Maruti Suzuki WagonR, Hyundai Creta and Tata Nexon** owner's
  manuals, with page numbers. `vehicle` is exactly `WagonR`, `Creta` or `Nexon`; `code` is `""`.
  Copy WARNING/CAUTION text word for word into `"warnings": [...]`: the bot quotes only that.
- `data/DATA.md`: sources, licences, build steps, counts, disagreements, gaps.
- Raw downloads go in `data/raw/` (gitignored). Check with `pytest tests/test_contract.py`.

### Nikhil: app
- `app.py` (Streamlit) calls `pipeline.answer(query)` and gets
  `{"answer", "sources", "declined", "reason"}` (full contract in `config.py`).
- `pipeline.answer()` on `main` is a placeholder with the right shape, so build against it now.
- States: spinner while answering, empty (no question yet), declined (show the reason and what to
  try, e.g. "share your OBD-II code"), error (catch exceptions, show a friendly message).
- Show sources as a numbered list matching the `[n]` citations, with link and page.

### Harsha: evaluation
- `tests/test_set.csv`, about 30 varied queries with the columns in `config.TEST_SET_COLUMNS`:
  exact codes, lower-case and spaced codes (`p 0420`), symptoms only, warning lights per car,
  manufacturer-specific codes, codes not in the data, and off-topic questions.
  `expected` is `answer`, `decline` or `ask_code`.
- `tests/evaluate.py`: hit@k (from `pipeline.retrieve`), correctness, groundedness, refusal
  accuracy (`ask_code` counts as declined). Write results to a file, then a failure analysis.
- A 5-minute deck outline.

### Abhay: pipeline
- `build_index()`: chunking (size/overlap in `config.py`), bge-small embeddings, FAISS.
- `retrieve()`: exact-code lookup first, else BM25 + vector fused with Reciprocal Rank Fusion.
- `answer()`: grounded, cites sources, declines below a threshold tuned on the test set, asks for
  the code when symptoms aren't enough, safety warnings quoted only from the matching manual, first.

## Rules for everyone
- **Never commit the Carley guide's text or chunks**, in any file. `index/` holds chunk text and is
  gitignored too. `tests/test_contract.py` checks this.
- Work on your own branch (`abhay/pipeline`, `pratham/data`, `nikhil/app`, `harsha/eval`), push it,
  and open a pull request into `main`. Never push to `main` directly.
- Don't change `config.py` contracts (field names, return shape, reasons, CSV columns) without
  telling the team first.
- Only Abhay adds collaborators or changes the repo's visibility.

## Setup
```
python -m venv .venv          # Python 3.12 recommended
.venv\Scripts\activate        # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
pytest tests/test_contract.py
streamlit run app.py
```
The pipeline uses Gemini if `GEMINI_API_KEY` is set in the environment (never commit a key).
Without one, or with `AUTOMEDIC_LLM=extractive`, it answers from the records alone, which is
enough to build the app and run the evaluation.

**Until `data/clean/records.jsonl` is merged**, the real pipeline has nothing to search:
`answer()` returns `reason="error"` and `retrieve()` raises `FileNotFoundError`. To work before
then, point it at the hand-written test fixture (made-up text, never cite it as a real source):
```
$env:AUTOMEDIC_RECORDS="tests/fixtures/sample_records.jsonl"   # macOS/Linux: export AUTOMEDIC_RECORDS=...
$env:AUTOMEDIC_LLM="extractive"
```
Unset both once the real data is in.
