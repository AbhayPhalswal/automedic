"""Shared guard tests. Light: no model downloads, no API keys. Run: pytest tests/test_contract.py"""
import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

BANNED = ("carley",)  # the Carley guide's text or chunks must never be committed


def _tracked_files():
    try:
        out = subprocess.run(["git", "ls-files"], cwd=config.ROOT, capture_output=True,
                             text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [line for line in out.splitlines() if line]


def test_no_carley_files_tracked():
    bad = [f for f in _tracked_files() if any(b in f.lower() for b in BANNED)]
    assert not bad, f"Carley guide material must not be committed: {bad}"


def test_no_index_tracked():
    bad = [f for f in _tracked_files() if f.startswith("index/")]
    assert not bad, f"index/ holds chunk text and is never committed: {bad}"


def test_records_match_schema():
    path = config.RECORDS_PATH
    if not path.exists():
        pytest.skip("data/clean/records.jsonl not there yet")
    ids = set()
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            rec = json.loads(line)
            for field, typ in config.RECORD_FIELDS.items():
                assert field in rec, f"line {n}: missing {field}"
                assert isinstance(rec[field], typ), f"line {n}: {field} has type {type(rec[field]).__name__}"
            for field, typ in config.OPTIONAL_RECORD_FIELDS.items():
                if field in rec:
                    assert isinstance(rec[field], typ), f"line {n}: {field} must be a list"
            assert rec["id"] not in ids, f"line {n}: duplicate id {rec['id']}"
            ids.add(rec["id"])
            assert rec["vehicle"] in ["", *config.VEHICLES], f"line {n}: vehicle {rec['vehicle']!r}"
            assert rec["code"] == rec["code"].upper(), f"line {n}: code must be upper case"
            assert not any(b in (rec["source"] + rec["url"]).lower() for b in BANNED), \
                f"line {n}: Carley guide material must not be committed"


def test_test_set_columns():
    path = config.TEST_SET_PATH
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == config.TEST_SET_COLUMNS
        for row in reader:
            assert row["expected"] in {"answer", "decline", "ask_code"}, row
            if row["expected_reason"]:
                assert row["expected_reason"] in config.DECLINE_REASONS, row


def test_answer_contract(monkeypatch, tmp_path):
    import pipeline
    # Keep this light: the fixture, no LLM, a throwaway index (never the real data or Gemini).
    monkeypatch.setenv("AUTOMEDIC_LLM", "extractive")
    if hasattr(pipeline, "configure"):
        pipeline.configure(config.ROOT / "tests" / "fixtures" / "sample_records.jsonl", tmp_path)
    try:
        _check_answers(pipeline)
    finally:
        if hasattr(pipeline, "configure"):
            pipeline.configure()


def _check_answers(pipeline):
    for q in ["", "What does P0420 mean?", "my car makes a noise"]:
        out = pipeline.answer(q)
        assert {"answer", "sources", "declined", "reason"} <= set(out)
        assert isinstance(out["answer"], str) and out["answer"]
        assert isinstance(out["sources"], list)
        assert isinstance(out["declined"], bool)
        assert (out["reason"] is None) == (not out["declined"])
        if out["reason"] is not None:
            assert out["reason"] in config.DECLINE_REASONS
        for s in out["sources"]:
            assert {"n", "id", "code", "title", "source", "url", "page", "vehicle", "licence"} <= set(s)
