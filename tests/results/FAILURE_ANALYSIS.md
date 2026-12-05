# Evaluation results and failure analysis

Test set: `tests/test_set.csv`, 37 questions. Script: `tests/evaluate.py`. Per-question results,
with full answers, are in `eval_extractive.csv` and `eval_gemini.csv`; the scores are in
`summary_*.json`. Run on 5 Dec 2026 against `main` (pipeline thresholds 0.58 / 0.80 / 0.67).

## How far to trust these numbers
- **Held out from tuning, but not independent.** The thresholds and chunk size were tuned on
  `tests/tune_set.csv` (42 questions). This test set was written afterwards by the same person, on
  manual pages the tuning set never used, and committed before the first evaluation run. Nothing in
  the pipeline, the thresholds or the expected outcomes was changed after seeing these results. A
  test set written by someone who hadn't seen the pipeline would be a stronger check.
- **37 questions is small.** One question is 2.7 points of accuracy.
- **Single questions only.** The follow-up questions and the chat memory (PR #5) are not measured
  here. They are checked by scripted conversations in `tests/test_real_data.py`. On these 37
  questions, PR #5 changed no decision; it changed only the wording of declines and questions.
- **Correctness and groundedness are word-overlap checks.** They can't judge meaning. So every
  sentence the groundedness check flagged, and every failure, was also read by hand (below).

## Scores

| | No key (extractive) | Gemini |
|---|---|---|
| Answers written by Gemini | none | 21 of 21 (no quota fallbacks in this run) |
| Retrieval hit@1 / hit@3 / hit@5 (22 questions with a right record) | 19 / 21 / 22 (0.86 / 0.95 / 1.00), MRR 0.92 | same retrieval |
| Refusal accuracy: declined exactly when it should (ask_code counts as declined) | 36/37 (0.97) | 36/37 |
| Reason accuracy (15 questions expected to decline or ask) | 13/15 (0.87) | 13/15 |
| Correctness, all questions | 34/37 (0.92) | 33/37 (0.89) by the script; 34/37 read by hand |
| Correctness, questions to answer | 21/22 | 20/22 by the script; 21/22 by hand |
| Correctness, questions to decline or ask | 13/15 | 13/15 |
| Groundedness (answered questions, word overlap) | 1.00, by construction | 0.85; by hand, 19 of 21 answers fully supported |
| Safety quotes word for word / first when expected | 2/2 / 2/2 | 2/2 / 2/2 |
| Codes in an answer that are in neither the question nor its sources | 0 | 0 |
| Median time per question | under 0.1 s | 1.4 s |

Gemini runs vary a little, even at temperature 0. An earlier Gemini run passed q18. Another had
6 answers fall back to extractive because the key is on the free tier, which allows 15 requests a
minute. `--sleep 4` keeps the script under that limit.

The two runs make the same decisions, because Gemini only writes the text. Correctness can
differ: a Gemini answer has to contain the reference facts in its own words.

## Failures

### q14 "airbag warning light creta": asked for the code instead of answering
- The Creta manual writes **"Air bag warning light"**, two words (page 103).
- A light question on a named car is only answered from a page that names the light. That check
  looks for the question's most specific word, "airbag", which the page doesn't contain. So the page
  was rejected and the bot asked for the code.
- Retrieval itself found the page at rank 4.
- **Fix (not applied, to keep this evaluation clean):** join "air bag" into "airbag" when the
  text is cleaned, or add it to the airbag synonym.

### q24 "I can smell fuel near my car": declined instead of asking questions
- The best match scored 0.57, just under the 0.58 decline threshold. Nothing in the data talks
  about smells, so the question looks off-topic.
- It should get follow-up questions. Its nearest matches are fuel-system codes (P0178, P0170,
  P0179), all just under the threshold (0.56 to 0.57).
- **Fix:** a short list of car-symptom words (smell, noise, vibration, smoke, leak) that move a
  borderline question from "decline" to "ask".

### q36 "what's the on-road price of a Nexon": asked diagnostic questions instead of declining
- Naming a car pulls the score into the "ask" band (between 0.58 and 0.80), so the bot asks which
  light is on. It should say that prices aren't in its data.
- This is the same weakness as the tuning set's "how much does a catalytic converter cost" and
  "best engine oil for my creta". The follow-up questions make it more visible.
- **Fix:** decline questions about price, cost, insurance, servicing schedules or "best" products
  before the thresholds are applied.

### q18 "icy road warning light came on in my creta" (Gemini only): a miss by the script, not by the bot
- Gemini wrote "drive more carefully"; the manual says "drive more attentively". So the reference
  check (at least 60% of the reference's words) failed.
- The answer is right and cited, and is counted correct when read by hand.

### q14 and q36 with Gemini: what the follow-up questions look like
- **q14:** Gemini says it doesn't have the manual page for the airbag light, then asks good
  questions.
- **q36 (Nexon price):** Gemini asks "Are you looking for the price in a specific city?" and asks
  about the variant. That suggests AutoMedic can give prices, which it can't. The rule-based
  questions ask about lights instead, which is wrong too, but less misleading.
- Both come from the q36 routing problem above. The decline rule for price and service questions
  would fix both.

## Groundedness: every flagged sentence, read by hand

The check flagged 11 sentences in 8 of the 21 Gemini answers. Read against the cited records:

| Question | Flagged sentence | Verdict |
|---|---|---|
| q06 P-0505 | "The P0505 code means your car's idle control system is not working correctly [1]." | Supported: a rewording of "Idle Control System Malfunction" |
| q06 P-0505 | "This system helps manage your engine's speed when you are not pressing the gas pedal [1]." | **Not supported.** It explains the term from general knowledge, which the prompt forbids |
| q08 P0130 | "This code relates to your car's fuel and air metering system [1]." | Supported: the record says "(Fuel and Air Metering)" |
| q09 P0301 Creta | "If your Malfunction Indicator Lamp (MIL) is on, you should be aware of the following:" | A lead-in, no claim |
| q10 P0455 Nexon | "This system helps manage your vehicle's emissions [1]." | **Not supported.** General knowledge about the evaporative emission system |
| q15 EPB Creta | "If the light stays on, it means there is a malfunction with the EPB system [2]." | Supported (p. 106) |
| q15 EPB Creta | "This happens when the ESC is not working properly, but it does not mean there is a problem with your EPB [1]." | Supported (p. 106, the right section cited) |
| q16 oil pressure Creta | "This can happen if you do not have enough engine oil [2]." | Supported: "due to insufficient engine oil" |
| q18 icy road Creta | "You should avoid speeding, accelerating quickly, braking suddenly, or making sharp turns [1]." | Supported: a close rewording of the manual |
| q22 DPF Nexon | "This light does not mean your car is broken [1]." | Supported: "DPF ON does not indicate a malfunction" |
| q22 DPF Nexon | "The light will stay on while the process is happening [1]." | Supported: on until regeneration is complete |

So 2 of 21 answers contain a sentence their sources don't support. Both are the same slip: Gemini
explains what a system does, although the prompt says not to. Word overlap under-counts
rewordings, so 0.85 is a floor. The two real slips are why it isn't 1.0.

## Safety warnings
Two questions named a car whose relevant page has a WARNING/CAUTION box: q09 (P0301 on a Creta)
and q11 (P0500 on a WagonR). In both runs, both answers quoted the warning word for word from the
`warnings` field, and put it first. No other answer quoted a warning, and none came from another
car's manual.

## Retrieval misses at rank 1
- **q14** airbag Creta: rank 4. Explained above.
- **q16** engine oil pressure, Creta: rank 2, but the miss is in **our label**, not in retrieval.
  The top hit, `creta-manual-p111-s1` (titled "Charging System Warning Light"), also describes the
  engine oil pressure light, and the test set lists only `-s2` and `-s3`. The label was left as
  committed.
- **q21** speed limit, Nexon: rank 2. The Nexon pages are tables run together. The ESP/DPF page
  scored just above the right one in the ranked search (cosine 0.695 against 0.686). The light-name
  rule then dropped it, and the answer led with the right page, p. 114.

## What to do next, in order
1. Treat "air bag" as "airbag" (q14).
2. Add a decline rule for price, cost, service schedule and "best X" questions (q36).
3. Add car-symptom words that turn a borderline decline into follow-up questions (q24).
4. Tighten the prompt line about technical terms, or drop LLM sentences that the check finds
   unsupported.
5. Add a multi-turn test set for the follow-up questions, written by someone who didn't build the
   pipeline.
