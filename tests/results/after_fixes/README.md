# After the post-evaluation fixes: not a held-out result

The held-out results are one folder up and are unchanged. This folder is the same 37-question
test set, run in extractive mode (no key) after three fixes chosen from those results:

1. **"Air bag" counts as "airbag"** when checking that a manual page names the light asked about.
   The Creta manual writes "Air bag warning light". Only the check changed; the text shown to
   users did not.
2. **A decline rule for prices, costs, insurance, servicing schedules and "best X" questions**
   that have no code in them. A question with a code is still explained.
3. **The follow-up questions ask only about the car, the light, what the car is doing, and the
   code.** Gemini is told not to ask about prices, places or variants. For a light the manual
   pages don't cover, it says exactly that.

Two rows changed, both as intended. Every other row is the same as before:

| | Held-out run | After the fixes |
|---|---|---|
| q14 "airbag warning light creta" | asked for the code | answered from p. 103 |
| q36 "what's the on-road price of a Nexon" | asked questions | declined |
| Correct | 34/37 | 36/37 |
| Refusal accuracy | 36/37 | 37/37 |
| Reason accuracy | 13/15 | 14/15 |

The fixes were chosen after seeing these questions fail, so 36/37 is **not** a fair estimate of
accuracy on new questions. The held-out number is 34/37. q24 ("I can smell fuel near my car") is
still declined instead of getting follow-up questions.

The thresholds are unchanged. Re-running `python pipeline.py tune tests/tune_set.csv` picks the
same three values.

Run: `python tests/evaluate.py --llm extractive --out tests/results/after_fixes`
