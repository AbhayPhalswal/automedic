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
| Chunking | one text per record (code, title, description, causes, steps, warnings); records over **200 words** split into 200-word windows with **40-word overlap**, each chunk keeps the code and title |
| Embeddings | `BAAI/bge-small-en-v1.5` (384-dim, free, CPU) via fastembed, cosine similarity |
| Vector store | FAISS `IndexFlatIP` in `index/` (gitignored) |
| Retrieval | OBD-II code in the question → exact lookup; otherwise BM25 (rank-bm25) + vector, fused with Reciprocal Rank Fusion (k = 60), top 5 |
| Declining | on the best hit's cosine: below `DECLINE_THRESHOLD` → decline; a generic code needs `ANSWER_THRESHOLD`, a manual page of the user's car `MANUAL_THRESHOLD`; in between → ask for the code. Tuned with `python pipeline.py tune` |
| Generation | Gemini `gemini-3.1-flash-lite`, temperature 0, answers only from numbered sources. Without `GEMINI_API_KEY` (or with `AUTOMEDIC_LLM=extractive`) the answer is assembled from the records |
| Safety | WARNING/CAUTION text quoted word for word from the manual of the car the user names, placed first; other cars' manuals are never used |

## Run
```
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
$env:GEMINI_API_KEY="..."         # optional. cmd: set GEMINI_API_KEY=...  macOS/Linux: export GEMINI_API_KEY=...
python pipeline.py build          # build the index from data/clean/records.jsonl
python pipeline.py ask "What does P0420 mean?"
python pipeline.py tune           # pick the decline thresholds on tests/test_set.csv
streamlit run app.py
```

## Evaluate
```
python tests/evaluate.py
```

## Team
| Who | Part |
|---|---|
| Abhay | pipeline (`pipeline.py`) |
| Pratham | data (`data/`) |
| Nikhil | app (`app.py`) |
| Harsha | evaluation (`tests/`) |

Contracts between the parts are in [config.py](config.py). Team rules are in [CLAUDE.md](CLAUDE.md).
