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

## Run
```
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python pipeline.py build          # build the index from data/clean/records.jsonl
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
