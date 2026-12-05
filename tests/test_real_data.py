"""Checks on Pratham's real records. Skipped until data/clean/records.jsonl is there.

Builds a throwaway index (~10 s after the model is cached). Extractive mode: no API key needed.
Run: pytest tests/test_real_data.py
"""
import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402
import pipeline  # noqa: E402

pytestmark = pytest.mark.skipif(not config.RECORDS_PATH.exists(), reason="records.jsonl not merged yet")
TUNE_SET = ROOT / "tests" / "tune_set.csv"


@pytest.fixture(scope="module", autouse=True)
def real_index(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("AUTOMEDIC_LLM", "extractive")
    pipeline.configure(config.RECORDS_PATH, tmp_path_factory.mktemp("real_index"))
    yield
    pipeline.configure()
    mp.undo()


def test_tune_set_retrieval_hit_at_3():
    with TUNE_SET.open(encoding="utf-8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["relevant_ids"]]
    misses = []
    for r in rows:
        rel = set(r["relevant_ids"].split(";"))
        hits = pipeline.retrieve(r["query"], k=3)
        if not rel & ({h["id"] for h in hits} | {h["code"] for h in hits}):
            misses.append(r["query"])
    assert not misses, misses


def test_every_check_engine_page_found():
    assert set(pipeline._load_index().mil_pages) == set(config.VEHICLES)


def test_warnings_never_reach_the_llm():
    for rec in pipeline._load_index().records.values():
        context = pipeline.record_text(rec, with_warnings=False)
        for w in rec.get("warnings") or []:
            middle = " ".join(pipeline.clean_text(w).split()[2:10])
            assert middle not in context, rec["id"]


@pytest.mark.parametrize("query,car,page", [("P0300 on my WagonR", "WagonR", 78),
                                            ("p 0420 on my creta", "Creta", 107)])
def test_code_on_a_car_quotes_its_check_engine_warning(query, car, page):
    out = pipeline.answer(query)
    assert out["answer"].startswith(f"> ⚠️ **From the {car} owner's manual, p. {page}:**")


def test_unknown_and_off_topic_declined():
    assert pipeline.answer("What is P1234?")["reason"] == "unknown_code"
    assert pipeline.answer("best pizza in Delhi")["reason"] == "low_confidence"


@pytest.mark.parametrize("query", ["tyre pressure light WagonR", "4WD light nexon", "DPF light on my WagonR"])
def test_light_missing_from_the_cars_pages_asks_for_code(query):
    out = pipeline.answer(query)
    assert out["reason"] == "need_code" and out["sources"] == []


def test_light_on_the_cars_pages_is_answered():
    out = pipeline.answer("airbag light on my wagonr")
    assert not out["declined"] and out["sources"][0]["id"] == "wagonr-manual-p77-s1"


def _chat(*messages):
    """Send messages one after another, as the app does; return every reply."""
    history, outs = [], []
    for m in messages:
        out = pipeline.answer(m, history=history)
        history += [{"role": "user", "content": m},
                    {"role": "assistant", "content": out["answer"], "reason": out["reason"]}]
        outs.append(out)
    return outs


@pytest.mark.parametrize("first,reply,want", [
    ("my car shakes when idling", "it's a WagonR, the check engine light is blinking", {"wagonr-manual-p78-s1"}),
    ("check engine light is on", "wagonr", {"wagonr-manual-p78-s1"}),
    ("my wagonr shakes when idling", "P0300", {"P0300", "wagonr-manual-p78-s1"}),
])
def test_follow_up_answers_use_what_was_said_before(first, reply, want):
    asked, answered = _chat(first, reply)
    assert asked["reason"] == "need_code" and "?" in asked["answer"]
    assert not answered["declined"], answered["answer"]
    got = {s["id"] for s in answered["sources"]} | {s["code"] for s in answered["sources"]}
    assert want <= got, got


def test_off_topic_after_questions_still_declined():
    asked, off = _chat("my car shakes when idling", "best pizza in Delhi")
    assert asked["reason"] == "need_code"
    assert off["declined"] and off["reason"] == "low_confidence"


def test_no_lights_reply_is_not_read_as_a_light():
    asked, again = _chat("my car shakes when idling", "it's a creta, no lights on the dashboard")
    assert again["reason"] == "need_code", again["answer"]
    assert "covers that light" not in again["answer"] and "Which car" not in again["answer"]
    assert "warning light on the dashboard" not in again["answer"]


@pytest.mark.parametrize("query", ["airbag warning light creta", "air bag light on my creta"])
def test_creta_air_bag_page_answers_airbag(query):
    out = pipeline.answer(query)
    assert not out["declined"] and "creta-manual-p103-s2" in {s["id"] for s in out["sources"]}


@pytest.mark.parametrize("query", ["what's the on-road price of a Nexon", "best engine oil for my creta",
                                   "insurance cost for my wagonr"])
def test_price_and_recommendation_questions_declined(query):
    out = pipeline.answer(query)
    assert out["declined"] and out["reason"] == "low_confidence" and out["answer"] == pipeline.OUT_OF_SCOPE_TEXT


def test_a_code_with_cost_is_still_explained():
    out = pipeline.answer("P0420 repair cost")
    assert not out["declined"] and "P0420" in {s["code"] for s in out["sources"]}


def test_cost_question_after_follow_up_questions_declined():
    asked, cost = _chat("my car shakes when idling", "how much will it cost to fix")
    assert asked["reason"] == "need_code"
    assert cost["declined"] and cost["reason"] == "low_confidence"
