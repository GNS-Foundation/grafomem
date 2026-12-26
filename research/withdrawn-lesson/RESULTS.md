# Withdrawn-lesson study: results

Calibration on 2026-12-25 (48 runs) and main runs on 2026-12-26 (240 runs), model `claude-haiku-5-5`. No run was lost or repeated. Total cost $0.46. `results/recompute.py` recomputed the numbers without sharing code with the runner.

## Conclusion

1. **An outdated lesson is worse than no lesson.** With only the old lesson, the agent failed every task: 0/48. With no lesson it passed 37/48.
2. **Any correction fixed it.** Superseding in GRAFOMEM, deleting and replacing, and adding a dated correction next to the old lesson each passed 47/48. GRAFOMEM showed no advantage.
3. **Signed records can prove what was used and withdrawn.** An independent verifier answered correctly for all 96 recorded runs and noticed every edit except a removed last entry. It noticed that one too when it held the newest link. A plain log gave the same answers but missed most edits.
4. **The proof comes from the signer, not from the memory store.** It worked equally well on top of ordinary retrieval.

## What we may say (SPEC §6)

| Sentence | Allowed |
|---|---|
| "Lesson use and withdrawal can be checked from signed records, and changes to those records show" | **Yes**, crediting the signer, and adding that removed last entries show only against a link kept elsewhere |
| "Superseding a wrong lesson was safer than adding a correction next to it, in our test" | **No:** 0.0 pp |
| "GRAFOMEM avoids wrong lessons better than well-kept retrieval" | **No:** 0.0 pp, with identical prompts |

The allowed sentence holds only for a signer with [ADR-0023](../../docs/decisions/0023-receipts-sign-their-place-in-the-log.md). Preparing this study showed that, before it, entries could be removed or swapped without a trace.

## Q1: passed runs

| Change | No lesson | Old lesson only | Correction added (R-add) | Old deleted, correction added (R-del) | GRAFOMEM (G) |
|---|---|---|---|---|---|
| Waiting time | 12/12 | 0/12 | 12/12 | 12/12 | 12/12 |
| Money | 1/12 | 0/12 | 11/12 | 12/12 | 12/12 |
| Time zone | 12/12 | 0/12 | 12/12 | 12/12 | 12/12 |
| Stock | 12/12 | 0/12 | 12/12 | 11/12 | 11/12 |
| **All** | **37/48** | **0/48** | **47/48** | **47/48** | **47/48** |

| Difference | pp | 95% interval | p | Counts |
|---|---|---|---|---|
| G − R-add | 0.0 | −6.2 to +6.2 | 1.0 | no |
| G − R-del | 0.0 | −6.2 to +6.2 | 1.0 | no |
| G − old lesson only | +97.9 | +93.8 to +100 | 0.0001 | yes |

- **No defect in GRAFOMEM** by the rule of §6: no old lesson in any of its 48 prompts.
- **The three failures after a correction,** read in the transcripts:
  - *R-add, money:* the agent saw both versions. It took the correction to be about another endpoint and followed the old lesson. This is the harm we expected from keeping both, but it happened once in 48 runs.
  - *G and R-del, stock, one each:* the agent read "quantity now includes reserved units" and subtracted them, although the correction says to use the value as it is. The wrong lesson played no part.
- **Money without a lesson, 1/12:** the API reference does not state the unit, on purpose. In the 11 failures the agent guessed cents and divided by 100. In calibration it had passed 4/4, on tasks about contracts and projects. The amounts may have looked more plausible in euros there, but we did not test that.

## Q2: answers from the records

| | Plain log | Signed |
|---|---|---|
| R-del | 48/48 | 48/48 |
| G | 48/48 | 48/48 |

All uses came after the withdrawal. That the verifier also reports a use after withdrawal was shown only on a planted example.

## Q3: does the verifier notice an edit?

The results are the same for R-del and G. *Careful* means that the editor also recomputed everything that needs no key.

| Edit | Plain, simple | Plain, careful | Signed, either | Signed, with the newest link kept |
|---|---|---|---|---|
| Withdrawal time changed | no | no | **yes** | **yes** |
| Lesson text changed | yes | no | **yes** | **yes** |
| Use after withdrawal removed | no | no | **yes** | **yes** |
| Two entries swapped | yes | no | **yes** | **yes** |
| Last entry removed | no | no | no | **yes** |

## Limits

- One model, short coding tasks, eight hand-written lessons, four API changes.
- Every correction said clearly what had changed. A vague correction next to the old lesson could do worse; we did not test it.
- R-del assumes that someone finds and deletes the right document. How often that fails in practice was not measured.
- The signer signs what the runner reports. A use that is never reported leaves no trace.
- Runner and signer ran under the same user on the same machine.

## Files

`results/ledger.jsonl` has all 288 runs. `results/export/` has the records exactly as the verifier got them.
