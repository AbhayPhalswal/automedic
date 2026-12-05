# AutoMedic: 5-minute deck outline

Seven slides, about 5 minutes. Times are speaking time. The numbers come from `tests/results/`
(37-question test set; see `tests/results/FAILURE_ANALYSIS.md`).

## 1. The problem (0:30)
- A warning light comes on, or a garage reads out "P0420". The owner doesn't know if it's urgent.
- BS-VI cars in India have OBD (stage 1 from April 2020, stage 2 from April 2023), so codes are
  everywhere. Web answers are generic, unsourced, and often wrong for the owner's own car.
- **AutoMedic** explains a trouble code or a warning light, cites where every sentence comes from,
  quotes the car manual's own safety warning first, and says so when it doesn't know.

## 2. The data (0:45)
- 520 records:
  - 469 generic OBD-II codes, P0100 to P0804, from **dtcdb** (MIT licence), checked against the
    **Delaware DMV** list.
  - 51 warning-light sections, with page numbers, from the owner's manuals of the **WagonR**
    (11), **Creta** (32) and **Nexon** (8).
- 7 records carry WARNING/CAUTION text copied word for word. It is the only safety text the bot
  ever shows.
- Be honest about the limits:
  - The code list gives only meanings: no causes, no fixes.
  - The Delaware check isn't independent, because dtcdb was partly built from it.
  - Some generic codes are missing, for example P0128.
  - The Carley guide was used only offline and is never committed.

## 3. How it works (1:00)
One diagram: question, then route, then decide, then write.
- **A code in the question** (`p 0420`, `P-0505`): exact lookup. If a car is named, that car's
  check-engine-light page is attached too.
- **A light on a named car**: search only that car's manual, with everyday names mapped to the
  manual's words ("battery light" becomes "charging system warning light"). The page must actually
  name the light.
- **Anything else**: hybrid search, BM25 plus bge-small vectors (FAISS), fused with Reciprocal Rank
  Fusion. Chunks are 120 words with 30 overlap.
- **Decide with thresholds on cosine similarity** (0.58 / 0.80 / 0.67, tuned on our own 42-question
  set):
  - answer;
  - ask follow-up questions (which car, which light, the code from a scanner);
  - decline.
- **Write:** Gemini 3.1 Flash-Lite writes from the numbered sources only, with a [n] citation on
  every sentence. The safety warning is quoted first, untouched. With no key, or when Gemini fails,
  the answer is built from the records themselves.

## 4. Live demo (1:00)
1. `P0300 on my WagonR`: the manual's "stop your vehicle immediately" warning comes first, then the
   code's meaning, with sources and page numbers.
2. `oil light on nexon`: the Nexon manual page.
3. `my car shakes when idling`: AutoMedic asks which car, whether a light is on, and for the code.
   Reply `it's a WagonR, the check engine light is blinking` and it lands on WagonR page 78.
4. `P1300` and `best pizza in Delhi`: declined, saying why.

## 5. Evaluation (0:45)
37 held-out questions:
- exact, lower-case and spaced codes
- codes on a named car
- warning lights per car
- symptoms only
- maker-specific, body and network codes
- missing codes
- off-topic

| | No key (extractive) | Gemini |
|---|---|---|
| Retrieval hit@1 / hit@3 / hit@5 | 0.86 / 0.95 / 1.00 | same retrieval |
| Right decision (answer / ask / decline) | 36/37 | 36/37 |
| Right reason for declines | 13/15 | 13/15 |
| Correct overall | 34/37 | 33/37 (34/37 read by hand) |
| Groundedness (sentences supported by their cited source) | 1.00 (by construction) | 0.85 by word overlap; 19 of 21 answers fully supported, read by hand |
| Safety quotes word for word, and first | 2/2, 2/2 | 2/2, 2/2 |

Say plainly: the same person who tuned the thresholds wrote this test set, after tuning. It is
held out from tuning, but it isn't independent.

## 6. What failed, and why (0:45)
- **"airbag warning light creta"**: the Creta manual writes "Air bag", two words. The rule that a
  page must name the light didn't match, so the bot asked for the code instead of answering.
  Fix: treat "air bag" as "airbag".
- **"I can smell fuel near my car"**: declined instead of asking questions. Smells aren't in the
  data, so the similarity was below the decline threshold.
- **"what's the on-road price of a Nexon"**: asked questions instead of declining. A named car pulls
  the score into the "ask" band, and Gemini's questions even ask which city. Price and service
  questions need their own decline rule.
- **Gemini, now and then, explains a term from general knowledge** (for example, what an idle
  control system does), even though the prompt forbids it. It was caught by the groundedness check
  (2 of 21 answers, read by hand).
- **Fixed after the evaluation**, and measured separately so the held-out 34/37 stays the
  headline:
  - "air bag" now counts as "airbag";
  - price, cost and service questions are declined by rule;
  - the follow-up questions stay on the car, the light and the code.
  - On the same 37 questions this gives 36/37, but that number isn't held out
    (`tests/results/after_fixes/`).

## 7. Limits and next steps (0:15)
- Meanings only, three cars, and only the warning-light pages of their manuals.
- The follow-up chat is checked by scripted tests, not by the 37-question evaluation.
- Next:
  - add causes and fixes from a source we're allowed to use;
  - ask follow-up questions about smells, noises and leaks instead of declining them;
  - add a multi-turn test set, written by someone who didn't build the pipeline.
- Team:
  - data: Pratham;
  - pipeline and evaluation: Abhay;
  - app: Nikhil.
