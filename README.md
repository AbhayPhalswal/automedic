# AutoMedic

A retrieval-augmented chatbot that explains OBD-II diagnostic trouble codes: what a code means,
likely causes and fixes. It cites its sources and declines questions the data can't support.
Group project for the Origins of AI end-term.

## How it works
1. **Data**: `data/clean/records.jsonl`, built from the dtcdb code list (MIT) checked against the
   Delaware DMV list, plus warning-light pages of the WagonR, Creta and Nexon owner's manuals.
   See [data/DATA.md](data/DATA.md).
2. **Index**: records are chunked and embedded with `BAAI/bge-small-en-v1.5` into FAISS.
3. **Retrieval**: an OBD-II code in the question is looked up exactly; otherwise BM25 and vector
   search are fused with Reciprocal Rank Fusion.
4. **Answer**: grounded in the retrieved records with numbered citations. It declines when nothing
   is close enough and asks for the code when symptoms alone aren't enough. Safety warnings are
   quoted word for word from the matching car's manual, first.

## Pipeline settings (all in `config.py`)
| Step | Choice |
|---|---|
| Chunking | one text per record (code, title, description, causes, steps, warnings), with PDF line breaks and split words joined; records over **120 words** split into 120-word windows with **30-word overlap**, each chunk keeps the code and title. 120/30 put the right manual page first for 15 of 16 warning-light questions, 200/40 for 13 |
| Embeddings | `BAAI/bge-small-en-v1.5` (384-dim, free, CPU) via fastembed, cosine similarity |
| Vector store | FAISS `IndexFlatIP` in `index/` (gitignored) |
| Retrieval | OBD-II code in the question → exact lookup, plus the check-engine-light page of the car the user names (chosen by rule: a stored code is what turns that light on). Otherwise BM25 (rank-bm25) + vector, fused with Reciprocal Rank Fusion (k = 60), top 5. A question about a light on a named car searches only that car's manual, with everyday names mapped to the manual's ("battery light" → charging system warning light). The page must also name the light asked about (its most specific word, e.g. "tyre"): similarity alone can't tell a WagonR ABS page from the tyre-pressure light the WagonR pages don't have, so that asks for the code |
| Declining | on the best hit's cosine: below `DECLINE_THRESHOLD` → decline; a generic code needs `ANSWER_THRESHOLD`, a manual page of the user's car `MANUAL_THRESHOLD`; in between → ask for the code. Tuned on the real records with `python pipeline.py tune tests/tune_set.csv` (42 questions, kept apart from `tests/test_set.csv` so the evaluation stays held-out) |
| Follow-up questions | when a description fits several faults (`need_code`), AutoMedic asks up to three short questions: which car, which light and how it looks, when it happens, the scanner's code. Gemini writes them if set up, otherwise they are rule-based; they only ask, never name causes or fixes. `answer(query, history=...)` takes the chat so far, so the reply is read with what was said before |
| Generation | Gemini `gemini-3.1-flash-lite`, temperature 0, answers only from numbered sources. Without `GEMINI_API_KEY` (or with `AUTOMEDIC_LLM=extractive`) the answer is assembled from the records |
| Safety | only the records' `warnings` (WARNING/CAUTION boxes checked against the PDFs) are quoted, word for word, from the manual of the car the user names, placed first. The LLM never sees that text, and other cars' manuals are never used |

## Run
```
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
$env:GEMINI_API_KEY="..."         # optional. cmd: set GEMINI_API_KEY=...  macOS/Linux: export GEMINI_API_KEY=...
python pipeline.py build          # build the index from data/clean/records.jsonl
python pipeline.py ask "What does P0420 mean?"
python pipeline.py tune tests/tune_set.csv   # pick the decline thresholds
streamlit run app.py
```

## Evaluate
```
python tests/evaluate.py --llm extractive    # no key needed
python tests/evaluate.py --llm gemini --sleep 4   # free-tier keys allow 15 requests a minute
```
37 held-out questions in `tests/test_set.csv`. Results, per question and summed up, go to
`tests/results/`; read [the failure analysis](tests/results/FAILURE_ANALYSIS.md) first. The deck
outline is in [docs/DECK_OUTLINE.md](docs/DECK_OUTLINE.md).

## Team
| Who | Part |
|---|---|
| Abhay | pipeline (`pipeline.py`), evaluation (`tests/test_set.csv`, `tests/evaluate.py`, `tests/results/`), deck outline |
| Pratham | data (`data/`) |
| Nikhil | app (`app.py`) |

Contracts between the parts are in [config.py](config.py). Team rules are in [CLAUDE.md](CLAUDE.md).
