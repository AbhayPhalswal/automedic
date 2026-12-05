"""AutoMedic evaluation. Owner: Abhay.

Runs every question in tests/test_set.csv (columns in config.TEST_SET_COLUMNS) through
pipeline.retrieve() and pipeline.answer() and writes
    tests/results/eval_<llm>.csv        one row per question, with the full answer
    tests/results/summary_<llm>.json    the scores below and the ids that failed

Scores
  hit@1/3/5, MRR    rows with relevant_ids: rank of the first relevant record (id or code)
                    in pipeline.retrieve(query, k=5)
  refusal accuracy  declined == (expected != "answer"); ask_code counts as declined
  reason accuracy   rows expected to decline or ask for the code: reason == expected_reason
  correctness       expected answer: answered, a relevant record among the cited sources, and
                    the reference facts in the answer (>= 60% of their content words, so a
                    paraphrase passes); expected decline/ask_code: declined for that reason
  groundedness      answered rows: share of the answer's sentences whose content words are
                    mostly (>= 60%) in the records they cite. A sentence with no citation counts
                    as unsupported. The pipeline's fixed sentences are left out. In extractive
                    mode the answer is the records' own text, so this is near 1 by
                    construction: it only measures something with the LLM.
  safety            the quoted warning lines must be word for word in a cited record's
                    `warnings`, and come first when the named car's relevant page has warnings
  extra codes       codes in the answer that are in neither the question nor the sources

Run (from the repo root):
    python tests/evaluate.py --llm extractive     no key needed, deterministic
    python tests/evaluate.py --llm gemini         needs GEMINI_API_KEY; rows that fell back to
                                                  extractive are counted in the summary
"""
import argparse
import collections
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402

RESULTS_DIR = ROOT / "tests" / "results"
K = 5
MIN_RECALL = 0.6
MIN_SUPPORT = 0.6

WORD_RE = re.compile(r"[a-z0-9]+")
CITE_RE = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")
CODE_RE = re.compile(r"\b[PBCU][0-3][0-9A-F]{3}\b")
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?!\[)")
# The pipeline's own fixed sentences: not claims from the sources, so not scored.
FIXED = ("my sources give only the meaning", "my sources only cover", "my code list has", "note:", "sources disagree")
STOP = set("""a an and are as at be been but by can could do does for from had has have if in into
is it its may might more most must no not of on or our please should so such than that the their
them then there these they this those to too was were what when which while who will with would
you your yours i me my we us also only any some just very about after before because being both
each few here how its once other out over same under until up""".split())


def stems(text: str) -> set[str]:
    """Content words, cut to 5 letters so 'decreases' matches 'decrease'."""
    return {w[:5] for w in WORD_RE.findall(text.lower()) if (w.isdigit() or len(w) >= 3) and w not in STOP}


def split_ids(value: str) -> list[str]:
    return [x.strip() for x in (value or "").split(";") if x.strip()]


def outcome(out: dict) -> str:
    if not out["declined"]:
        return "answer"
    return "ask_code" if out["reason"] == "need_code" else "decline"


def record_text(rec: dict) -> str:
    parts = [rec.get("code", ""), rec.get("title", ""), rec.get("description", ""), rec.get("vehicle", ""),
             rec.get("source", ""), *rec.get("warnings", []), *rec.get("causes", []), *rec.get("steps", [])]
    return " ".join(str(p) for p in parts if p)


def cites(text: str) -> set[int]:
    return {int(x) for m in CITE_RE.findall(text) for x in re.findall(r"\d+", m)}


def cited_sentences(answer: str) -> list[tuple[str, set[int]]]:
    """(sentence, citations) for the answer, without the quoted safety lines (checked on their
    own). A citation also covers the uncited sentences before it in the same paragraph, the
    usual way a passage is cited once at its end."""
    out = []
    for line in answer.splitlines():
        line = line.strip()
        if not line or line.startswith(">") or set(line) <= {"-", " "}:
            continue
        line = re.sub(r"^([-*]|\d+\.)\s+", "", line)
        pairs, carry = [], set()
        for sent in reversed([x for x in SENT_SPLIT.split(line) if x.strip()]):
            carry = cites(sent) or carry
            pairs.append((sent, carry))
        out += reversed(pairs)
    return out


def groundedness(answer: str, by_n: dict[int, dict]) -> tuple[float | None, list[str]]:
    scored, unsupported = 0, []
    for sent, cited in cited_sentences(answer):
        plain = CITE_RE.sub(" ", sent).replace("*", " ").replace("_", " ")
        if plain.strip().lower().startswith(FIXED):
            continue
        words = stems(plain)
        if len(words) < 3:  # headings like "Likely causes:" are too short to judge
            continue
        scored += 1
        support = set().union(*(stems(record_text(by_n[n])) for n in cited if n in by_n)) if cited else set()
        if not cited or len(words & support) / len(words) < MIN_SUPPORT:
            unsupported.append(sent.strip()[:160])
    return ((scored - len(unsupported)) / scored if scored else None), unsupported


def safety_check(answer: str, by_n: dict[int, dict]) -> tuple[int, int]:
    """(quoted warning lines, how many are word for word in a cited record's warnings)."""
    lines = [ln for ln in answer.splitlines() if ln.lstrip().startswith(">") and "⚠" in ln]
    ok = 0
    for ln in lines:
        m = re.search(r'"(.*)"', ln)
        quote = " ".join(m.group(1).split()) if m else ""
        cited = cites(ln)
        warnings = [" ".join(w.split()) for n in cited if n in by_n for w in by_n[n].get("warnings", [])]
        ok += bool(quote) and any(quote == w or quote in w for w in warnings)
    return len(lines), ok


def evaluate(llm: str, sleep: float = 0.0, out_dir: Path = RESULTS_DIR) -> dict:
    os.environ["AUTOMEDIC_LLM"] = llm
    import pipeline  # after AUTOMEDIC_LLM is set

    records = {r["id"]: r for r in pipeline.load_records(pipeline._records_path())}
    with config.TEST_SET_PATH.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    results = []
    for row in rows:
        relevant = split_ids(row["relevant_ids"])
        hits = pipeline.retrieve(row["query"], k=K)
        rank = next((i for i, h in enumerate(hits, 1)
                     if h.get("id") in relevant or (h.get("code") and h["code"] in relevant)), None)

        t0 = time.time()
        out = pipeline.answer(row["query"])
        seconds = round(time.time() - t0, 2)
        if sleep and llm == "gemini":
            time.sleep(sleep)

        got = outcome(out)
        by_n = {s["n"]: records.get(s["id"], {}) for s in out["sources"]}
        r = {"id": row["id"], "query": row["query"], "expected": row["expected"],
             "expected_reason": row["expected_reason"], "got": got, "reason": out["reason"] or "",
             "mode": out.get("mode", ""), "rank": rank or "", "confidence": out.get("confidence", ""),
             "seconds": seconds}
        r["refusal_ok"] = out["declined"] == (row["expected"] != "answer")
        if row["expected"] == "answer":
            text = out["answer"]
            facts = split_ids(row["reference"])
            recalls = [len(stems(f) & stems(text)) / max(1, len(stems(f))) for f in facts]
            r["ref_recall"] = round(min(recalls), 2) if recalls else ""
            r["cited_relevant"] = any(s["id"] in relevant or (s.get("code") and s["code"] in relevant)
                                      for s in out["sources"])
            r["correct"] = (got == "answer" and r["cited_relevant"]
                            and all(x >= MIN_RECALL for x in recalls))
            r["reason_ok"] = ""
        else:
            r["ref_recall"] = r["cited_relevant"] = ""
            r["reason_ok"] = out["reason"] == row["expected_reason"]
            r["correct"] = out["declined"] and r["reason_ok"]

        r["groundedness"], r["unsupported"], r["extra_codes"] = "", "", ""
        r["safety_lines"] = r["safety_verbatim"] = r["safety_expected"] = r["safety_first"] = ""
        if got == "answer":
            g, unsupported = groundedness(out["answer"], by_n)
            r["groundedness"] = "" if g is None else round(g, 2)
            r["unsupported"] = " | ".join(unsupported)
            r["safety_lines"], r["safety_verbatim"] = safety_check(out["answer"], by_n)
            vehicle = row["vehicle"]
            r["safety_expected"] = any(records.get(i, {}).get("warnings") and records[i]["vehicle"] == vehicle
                                       for i in relevant) if vehicle else False
            r["safety_first"] = out["answer"].lstrip().startswith(">")
            known = {(a + b).upper() for a, b in pipeline.CODE_RE.findall(row["query"])}
            known |= {s.get("code") for s in out["sources"]}
            r["extra_codes"] = " ".join(sorted(set(CODE_RE.findall(out["answer"])) - known))
        r["answer"] = out["answer"]
        results.append(r)
        print(f"{r['id']} {'ok ' if r['correct'] else 'BAD'} {row['expected']:>8} -> {got:<8} "
              f"{r['reason']:<14} {r['mode']:<10} {row['query']}", flush=True)

    summary = summarise(results, llm)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / f"eval_{llm}.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)
    (out_dir / f"summary_{llm}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def summarise(results: list[dict], llm: str) -> dict:
    def share(xs):
        xs = [x for x in xs if x != ""]
        return {"value": round(sum(map(float, xs)) / len(xs), 3) if xs else None, "n": len(xs)}

    ranked = [r for r in results if r["expected"] == "answer"]
    ranks = [r["rank"] for r in ranked]
    answered = [r for r in results if r["got"] == "answer"]
    confusion = collections.Counter(f"{r['expected']} -> {r['got']}" for r in results)
    return {
        "llm_requested": llm,
        "rows": len(results),
        "answered_rows_by_mode": dict(collections.Counter(r["mode"] for r in answered)),
        "hit@1": share([x != "" and x <= 1 for x in ranks]),
        "hit@3": share([x != "" and x <= 3 for x in ranks]),
        "hit@5": share([x != "" for x in ranks]),
        "mrr": share([1 / x if x != "" else 0 for x in ranks]),
        "refusal_accuracy": share([r["refusal_ok"] for r in results]),
        "reason_accuracy": share([r["reason_ok"] for r in results]),
        "correctness": share([r["correct"] for r in results]),
        "correctness_answer_rows": share([r["correct"] for r in ranked]),
        "correctness_decline_rows": share([r["correct"] for r in results if r["expected"] != "answer"]),
        "groundedness": share([r["groundedness"] for r in answered]),
        "safety_lines_verbatim": {"lines": sum(r["safety_lines"] or 0 for r in answered),
                                  "verbatim": sum(r["safety_verbatim"] or 0 for r in answered)},
        "safety_first_when_expected": share([r["safety_first"] for r in answered if r["safety_expected"]]),
        "answers_with_extra_codes": [r["id"] for r in answered if r["extra_codes"]],
        "confusion": dict(sorted(confusion.items())),
        "failed": [r["id"] for r in results if not r["correct"]],
        "median_seconds": sorted(r["seconds"] for r in results)[len(results) // 2],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--llm", choices=["extractive", "gemini"], default="extractive")
    ap.add_argument("--sleep", type=float, default=0.0, help="seconds between Gemini calls")
    ap.add_argument("--out", type=Path, default=RESULTS_DIR,
                    help="folder for the results (default tests/results, the held-out run)")
    args = ap.parse_args()
    if args.llm == "gemini" and not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        sys.exit("--llm gemini needs GEMINI_API_KEY in the environment.")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    summary = evaluate(args.llm, args.sleep, args.out)
    print(json.dumps({k: v for k, v in summary.items() if k != "failed"}, indent=2))
    print("failed:", ", ".join(summary["failed"]) or "none")


if __name__ == "__main__":
    main()
