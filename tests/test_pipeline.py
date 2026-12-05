"""Pipeline tests on the hand-written fixture. No API key needed (extractive mode).

The first run downloads bge-small (~130 MB) into .cache/. Run: pytest tests/test_pipeline.py
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402
import pipeline  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "sample_records.jsonl"
DEV_SET = ROOT / "tests" / "fixtures" / "dev_set.csv"


@pytest.fixture(scope="module", autouse=True)
def fixture_index(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("AUTOMEDIC_LLM", "extractive")
    # thresholds tuned on this fixture, so the tests don't move when config.py is re-tuned on real data
    mp.setattr(config, "DECLINE_THRESHOLD", 0.57)
    mp.setattr(config, "ANSWER_THRESHOLD", 0.80)
    mp.setattr(config, "MANUAL_THRESHOLD", 0.73)
    pipeline.configure(FIXTURE, tmp_path_factory.mktemp("index"))
    yield
    pipeline.configure()
    mp.undo()


# ------------------------------------------------------------------ helpers
def test_find_codes_normalises():
    assert pipeline.find_codes("p 0420, P-0171 and P0420 again") == ["P0420", "P0171"]
    assert pipeline.find_codes("my 2019 Creta") == []


def test_find_vehicle():
    assert pipeline.find_vehicle("brake light on my Wagon R") == "WagonR"
    assert pipeline.find_vehicle("creta") == "Creta"
    assert pipeline.find_vehicle("my car") == ""


def test_manufacturer_specific():
    assert pipeline.is_manufacturer_specific("P1234")
    assert pipeline.is_manufacturer_specific("U2100")
    assert not pipeline.is_manufacturer_specific("P0420")


def test_clean_text_joins_pdf_line_breaks():
    assert pipeline.clean_text("brake warn-\ning light\nIndi­ cator") == "brake warning light Indicator"


def test_warning_text_never_in_description_or_llm_context():
    rec = {"id": "x", "code": "", "title": "Brake light", "vehicle": "Creta",
           "description": "The light comes on.\nWARNING: Do not drive with the brake light\non. See a dealer.",
           "causes": [], "steps": [], "warnings": ["WARNING: Do not drive with the brake light on."]}
    assert "Do not drive" not in pipeline.description_text(rec)
    assert "Do not drive" not in pipeline.record_text(rec, with_warnings=False)
    assert pipeline.safety_quotes(rec) == rec["warnings"]


def test_safety_quotes_only_from_warnings_field():
    rec = {"id": "x", "code": "", "title": "t", "vehicle": "WagonR", "causes": [], "steps": [],
           "description": "WARNING: text that was not checked against the PDF."}
    assert pipeline.safety_quotes(rec) == []


def test_query_synonyms():
    assert "malfunction indicator" in pipeline.expand_query("check engine light on")
    assert "charging" in pipeline.expand_query("battery light")
    assert pipeline.expand_query("how do I change a tyre") == "how do I change a tyre"


def test_light_terms():
    assert pipeline._light_terms("the oil light keeps blinking on my Wagon R") == ["oil"]
    assert pipeline._light_terms("warning light on my creta") == []


def test_chunking_overlap():
    rec = {"id": "x", "code": "P0000", "title": "t", "description": " ".join(f"w{i}" for i in range(450)),
           "causes": [], "steps": []}
    chunks = pipeline.chunk_record(rec, size=200, overlap=40)
    assert len(chunks) == 3
    first, second = chunks[0]["text"].split(), chunks[1]["text"].split()
    assert first[-40:] == second[-200:][:40]  # 40 words shared
    assert chunks[1]["text"].startswith("P0000 t")  # header kept on later chunks


# ------------------------------------------------------------------ retrieval
def test_exact_code_first():
    hits = pipeline.retrieve("whats p0420")
    assert hits[0]["id"] == "fx-P0420" and hits[0]["match"] == "exact"


def test_hybrid_finds_symptom():
    ids = [h["id"] for h in pipeline.retrieve("evap leak fuel cap")]
    assert ids[0] == "fx-P0442"


def test_other_cars_manuals_never_retrieved():
    for q in ["oil light came on in my Nexon", "oil pressure light"]:
        assert all(h["vehicle"] in ("", "Nexon") for h in pipeline.retrieve(q, k=10)), q
    assert all(not h["vehicle"] for h in pipeline.retrieve("oil pressure light", k=10))


# ------------------------------------------------------------------ answer
def test_answer_cites_sources():
    out = pipeline.answer("What does P0420 mean?")
    assert not out["declined"] and out["reason"] is None
    assert "[1]" in out["answer"]
    assert out["sources"][0]["id"] == "fx-P0420" and out["sources"][0]["n"] == 1


def test_code_on_a_named_car_attaches_its_check_engine_page():
    hits = pipeline.retrieve("P0171 on my nexon")
    assert [h["id"] for h in hits] == ["fx-P0171", "fx-nexon-mil"] and hits[1]["match"] == "manual"


def test_safety_quote_comes_first_and_is_verbatim():
    out = pipeline.answer("p 0420 on my creta")
    quote = "CAUTION (fixture text): Driving for a long time with the malfunction indicator lamp on may damage the emission control system."
    assert out["answer"].startswith("> ⚠️ **From the Creta owner's manual, p. 140:**")
    assert quote in out["answer"]
    assert {s["id"] for s in out["sources"]} == {"fx-P0420", "fx-creta-mil"}


def test_llm_never_sees_warning_text():
    hits = pipeline.retrieve("oil pressure warning light came on in my Creta")
    assert hits[0]["id"] == "fx-creta-oil"
    assert "WARNING (fixture text)" not in pipeline._context(hits)
    assert "WARNING (fixture text)" in pipeline.record_text(hits[0])  # still indexed for search


def test_no_safety_quote_without_a_car():
    out = pipeline.answer("What does P0420 mean?")
    assert "⚠️" not in out["answer"]


def test_unknown_code_declined_not_answered_from_neighbour():
    out = pipeline.answer("What is P0999?")
    assert out["declined"] and out["reason"] == "unknown_code" and out["sources"] == []


def test_manufacturer_specific_unknown_code_explained():
    out = pipeline.answer("What is P1234?")
    assert out["reason"] == "unknown_code" and "manufacturer-specific" in out["answer"]


def test_symptoms_ask_follow_up_questions():
    out = pipeline.answer("my engine takes forever to warm up")
    assert out["declined"] and out["reason"] == "need_code"
    assert "?" in out["answer"] and "OBD-II" in out["answer"]
    assert "WagonR, Creta or Nexon" in out["answer"]  # no car named yet, so it asks


def test_greetings_get_a_friendly_reply_not_a_decline():
    for q in ["hi", "Hello!", "good morning", "thanks", "thank you so much"]:
        out = pipeline.answer(q)
        assert not out["declined"] and out["sources"] == [] and out["mode"] == "chat", q
    assert pipeline.answer("thanks")["answer"] == pipeline.THANKS_TEXT
    out = pipeline.answer("hi, what does P0420 mean?")  # a real question is never taken for a greeting
    assert out.get("mode") != "chat" and out["sources"]


def _asked(user_text):
    return [{"role": "user", "content": user_text},
            {"role": "assistant", "content": "Which car is it?", "reason": "need_code"}]


def test_follow_up_query_only_after_questions():
    fq = pipeline._follow_up_query
    assert fq("wagonr", None) == "wagonr"
    answered = [{"role": "user", "content": "P0420"}, {"role": "assistant", "content": "...", "reason": None}]
    assert fq("wagonr", answered) == "wagonr"
    assert fq("wagonr", _asked("check engine light is on")) == "check engine light is on wagonr"
    assert fq("P0300", _asked("my wagonr shakes")) == "P0300 (WagonR)"
    assert fq("the oil light on my creta", _asked("my car shakes")) == "the oil light on my creta"


def test_off_topic_reply_to_a_question_still_declined():
    hist = _asked("my engine takes forever to warm up")
    assert pipeline._follow_up_query("What's the capital of France?", hist) == "What's the capital of France?"
    out = pipeline.answer("What's the capital of France?", history=hist)
    assert out["declined"] and out["reason"] == "low_confidence"


def test_off_topic_declined():
    out = pipeline.answer("What's the capital of France?")
    assert out["declined"] and out["reason"] == "low_confidence"


def test_wrong_manual_never_used():
    out = pipeline.answer("oil light came on in my Nexon")
    assert all(s["vehicle"] != "Creta" for s in out["sources"])
    assert "Creta" not in out["answer"]
    assert out["reason"] == "need_code"


def test_disagreement_flag_shown():
    out = pipeline.answer("P0171")
    assert "Sources disagree" in out["answer"] and "Delaware" in out["answer"]


def test_empty_query():
    assert pipeline.answer("   ")["reason"] == "empty_query"


def test_tune_recovers_fixture_thresholds():
    result = pipeline.tune(DEV_SET)
    assert result["balanced_accuracy"] == 1.0


def test_mentions_light_ignores_no_lights():
    assert pipeline.mentions_light("the oil light is on")
    assert not pipeline.mentions_light("no lights on the dashboard")
    assert not pipeline.mentions_light("my car shakes, no warning lights")


@pytest.mark.parametrize("q,caught", [
    ("what's the on-road price of a Nexon", True),
    ("how much does a new catalytic converter cost", True),
    ("insurance for my creta", True),
    ("how often should I service my wagonr", True),
    ("which is the best engine oil for my creta", True),
    ("oil light on nexon", False),
    ("low fuel light creta", False),
    ("service engine soon light on my wagonr", False),
    ("my car shakes when idling", False),
])
def test_out_of_scope_rule(q, caught):
    assert bool(pipeline.OUT_OF_SCOPE_RE.search(q)) == caught


def test_air_bag_matches_airbag():
    assert pipeline._light_tokens("Air bag warning light") == pipeline._light_tokens("airbag warning light")
