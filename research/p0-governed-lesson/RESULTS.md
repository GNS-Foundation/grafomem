# P0 results

Main and Q4 runs of 2026-12-25, made after Amendment 3 was merged. Subject model `claude-haiku-5-5`, 279 runs, no run lost or repeated. Numbers come from the ledgers in `results/ledgers/` and were recomputed by `results/recompute.py`, which shares no code with the runner.

## Verdict

| rule | result |
|---|---|
| K1 calibration fails twice | No. Sonnet 5.5 failed, Haiku 5.5 passed on the pooled gate only |
| K2 A3 − A0 < 15 pp | **Does not apply:** +76.7 pp [+53.3, +96.7] |
| K3 A3 − A1 includes 0 and < 5 pp | **Applies:** 0.0 pp, both arms 30/30 |
| K4 leakage or out-of-scope load | **Does not apply:** 0 in 45 A4 prompts, 0 in 18 out-of-scope A3 prompts |
| K5 €500 | No. The whole pilot has cost about €4.40 (USD counted 1:1) |

By K3, the conclusion is **"useful information, not adaptive advantage"**, and the performance question closes. A governed lesson made the tasks solvable, and plain retrieval of the same text did it equally well.

## Pass rates

| arm | cursor + idempotency (decides) | cursor | idempotency | retry_ms (apart) | tokens per run (deciding tasks) |
|---|---|---|---|---|---|
| A0 no lesson | 7/30 | 7/15 | 0/15 | 0/15 | 14,462 |
| A1 static retrieval | 30/30 | 15/15 | 15/15 | 15/15 | 10,481 |
| A2 sham | 12/30 | 12/15 | 0/15 | 0/15 | 13,300 |
| A3 governed lesson | 30/30 | 15/15 | 15/15 | 15/15 | 8,893 |
| A4 revoked | 12/30 | 11/15 | 1/15 | 0/15 | 15,062 |

| Q4, out of scope | cursor | idempotency | retry_ms |
|---|---|---|---|
| A0 no lesson | 6/6 | 0/6 | 6/6 |
| A3 scope checked | 6/6 | 0/6 | 6/6 |
| A3-naive scope skipped | 5/6 | 6/6 | 0/6 |

## Findings

**F1 — A delivered lesson raises Haiku's pass rate by 76.7 pp over no lesson.**
95% CI [+53.3, +96.7], 10 tasks × 3 reps. The sham, sent through the same loader, scored 12/30, so the lesson's content carries the effect: A3 − A2 = +60.0 pp [+33.3, +86.7].
*Caveats:* the calibration gate passed only when both quirks were pooled. The idempotency tasks went from 0/15 to 15/15 and carry more than half of the effect.

**F2 — The governed lesson does not beat static retrieval of the same text.**
A3 − A1 = 0.0 pp, 30/30 in both arms; retry_ms agrees, 15/15 in both. A3 cost 11% less per run, because its prompt carries one text instead of five. That comparison was not preregistered.
*Caveats:* both arms are at the ceiling, so these tasks could not have shown a small advantage. A1 worked with only 27 documents and always retrieved the lesson. The result says nothing about a corpus where retrieval misses.

**F3 — A revoked lesson did not reach the model.**
No A4 prompt contained the lesson's id or six consecutive words of it (45 of 45 clean). With the local port number masked, the A4 prompt is identical to the A0 prompt on all 15 tasks, so behavior has to return to baseline.
*Caveats:* this shows that the store and loader do what they claim. It is not evidence that a model forgets. A1 was never asked to revoke anything, so P0 does not show that static retrieval would do worse.

**F4 — The scope check prevented harm on one API and withheld useful help on another.**
A3 loaded no lesson on any out-of-scope task (18 of 18). Skipping the check broke every retry_ms task (6/6 to 0/6): the lesson says milliseconds, and the other API uses seconds. It also fixed every idempotency task (0/6 to 6/6): the lesson says to retry a `502`, and that is right for the other API too.
*Caveats:* 2 tasks per quirk. The pooled A3-naive − A0 figure (−5.6 pp) averages two opposite effects and should not be quoted. Amendment 3 noted that harm could not show on idempotency, but did not foresee the benefit.

## A warning about the intervals

A4 and A0 received identical prompts, so any difference between them is sampling noise. The preregistered interval still excludes zero: +16.7 pp [+6.7, +26.7]. With 10 tasks and 3 reps, this bootstrap is too narrow for differences of this size. A within-task permutation test, added after seeing the result, gives p = 0.11.

The same caution applies to A2 − A0 (+16.7 pp), which is not evidence that the sham helps. The verdicts do not depend on this: A3 − A0 has p < 0.001 in the permutation test, and A3 − A1 is exactly zero.

## Limits

One model, hand-written lessons, two deciding quirks, development data, and scope enforced by the loader rather than the store (SPEC §10). Three planned quirks had no lesson and were not run. A3's text is the same as the calibration oracle's, so F1 largely repeats the calibration.

## What this means for P1

SPEC §7 allows P1 only if K2 passes and either A3 beats A1, or Q3 and Q4 are clean and merit a sealed confirmatory test. A3 does not beat A1. Q3 and Q4 are clean, but mostly by construction. **Decision (maintainer, 2026-12-25): P0 is closed and P1 will not be run.**

## Data

- `results/ledgers/`: the unedited ledgers, one file per schedule.
- `results/transcripts/`: the full model sessions, one line per run, for the same schedules.
- `results/recompute.py`: recomputes the tables above and compares the prompts.

**One edit to the transcripts:** the maintainer's home folder path is replaced by `/Users/USER` (115 places). Each line gives the number of replacements and the SHA-256 of the original file. Nothing else in the sessions was changed.

The folder also holds the unscored formation and A0-estimate runs, and the first attempt that failed with HTTP 401. That folder has 6 dry runs with transcripts and 6 rejected calls, which never produced a session. Two later dry runs with the fake model (`a0-estimate-dry` and `calibrate-sonnet-dry`) are left out, because no real model took part.
