"""AutoMedic evaluation. Owner: Harsha. Due 3:30 PM IST.

Reads tests/test_set.csv (columns in config.TEST_SET_COLUMNS) and scores:
  - hit@k          a relevant_ids item is among pipeline.retrieve(query, k) ids or codes
  - correctness    the answer contains the reference facts
  - groundedness   every claim in the answer is supported by a cited source
  - refusal accuracy   declined == (expected != "answer"), plus reason match

Run:  python tests/evaluate.py
"""


def main() -> None:
    raise NotImplementedError("Harsha's PR adds this.")


if __name__ == "__main__":
    main()
