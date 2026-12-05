# Data card (owner: Pratham, due 2:30 PM IST)

To fill in:

- **Sources**: dtcdb code list (MIT), Delaware DMV code list, and the warning-light pages of the
  Maruti Suzuki WagonR, Hyundai Creta and Tata Nexon owner's manuals (edition, year, URL).
- **Licence / terms** of each source, and what we copy from it.
- **How records.jsonl was built**: steps, counts per source.
- **Disagreements**: how dtcdb was checked against the Delaware DMV list, how many codes disagree,
  and how they are flagged (`flags` field).
- **Known gaps**.

Schema: see `config.py` (`RECORD_FIELDS`, `OPTIONAL_RECORD_FIELDS`).
Raw downloads go in `data/raw/` (gitignored). The Carley guide is never committed, in any form.
