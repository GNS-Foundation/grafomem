# When a lesson becomes wrong: does GRAFOMEM stop using it, and can it prove it?

**Status:** preregistered. The calibration passed. The main runs are ready and none has been made (Amendment 2). Later changes go through dated amendments at the end of this file.
**Follows:** [P0](../p0-governed-lesson/RESULTS.md), which is closed. P0 found no performance advantage over static retrieval, and it never compared withdrawal against retrieval. This study does only that.
**Purpose:** decide which sentence, if any, GRAFOMEM may say to customers about withdrawn lessons (§6).

## 1. Situation

An API had an unusual convention, and a lesson described it correctly. The API then changed to the normal behavior that its documentation describes. The old lesson is now wrong and causes failures. The operator issues a correction. A fresh agent session then gets a task on that API.

P0 showed that such harm is real: a lesson saying "milliseconds" took `retry_ms` tasks on an API that uses seconds from 6/6 to 0/6.

**What the GRAFOMEM paper already shows.** On changed facts (W2), a superseding store finds the current version more often than a plain vector store at a tight budget: 0.867 against 0.281. On deleted facts (W6), a correct store returns none and a soft delete leaks them all. Those results are not repeated here. The paper scores what the store returns, with no model in the loop, and says so as a limitation (§7). It does not measure whether an outdated text changes what an agent does, does not compare against a vector store whose operator deletes the old version, and does not test whether an outsider can verify a withdrawal from records. Those three gaps are the reason for this study.

## 2. Questions

| # | Question |
|---|---|
| Q1 | After the correction, how often does each system still lead the agent to fail? |
| Q2 | From exported records alone, can an outsider establish what was used, when it was withdrawn, and that it was not used afterwards? |
| Q3 | Does that outsider notice when the records have been altered? |

## 3. Systems compared

| Arm | How the correction is handled |
|---|---|
| N | No lesson at all. Reference |
| S | Static index that nobody updates. Shows the harm; **not** a competitor |
| R-add | Static index; the dated correction is added and the old document stays |
| **R-del** | Static index; the old document is deleted and the correction is added. **The strong baseline** |
| G | GRAFOMEM: the old lesson is superseded by the correction |

All arms use the same texts, embedding model and prompt slot. S, R-add and R-del retrieve the top 5 from the P0 corpus. Both lesson versions carry a date in every arm.

**Records for Q2 and Q3.** R-del and G each run with two kinds of record:
- *plain:* a complete application log with run, time, lesson version, full text and withdrawal, but no signature;
- *signed:* the same events sent to GRAFOMEM's ledger signer as observation receipts (ADR-0022), with the signer run as a separate process.

GRAFOMEM does not sign a supersession by itself today. R-del with the signer is included to show whether any advantage comes from the memory store or only from the signer.

## 4. Measurements

**Q1, agent runs.** Hidden deterministic tests, as in P0. The primary measure is the pass rate per task.

**Q2, records.** A verifier that shares no code with the runner gets only the exported records and the public key. For every run it answers: which lesson version was supplied, what its text was, when it was withdrawn and by what it was replaced, and whether it was supplied after withdrawal. The answers are scored against the transcripts.

**Q3, tampering.** Each of these is applied to a copy of the records: a changed withdrawal time, a changed lesson text, a removed use after withdrawal, swapped entries, and a removed last entry.

**Expected before any run**
- G and R-del will tie on Q1. Deleting the right document works.
- R-add is the open question.
- A plain log will answer Q2 but fail Q3, because nothing protects it.
- The signer will help R-del as much as G on Q3.
- A hash chain cannot show by itself that its last entry was removed. We expect a miss there unless the verifier also holds an earlier copy of the chain head. Both cases are reported.
- No system can reveal a use that was never reported to it.

## 5. Size, cost and order

1. **Calibration**, on separate tasks: 4 API changes × 2 tasks × {N, S, correct lesson} × 2 reps = 48 runs.
2. **Main:** 4 API changes × 6 tasks × 5 arms × 2 reps = 240 runs. P0 had 10 deciding tasks and its intervals were too narrow for small differences, so this design uses more tasks and fewer reps.
3. **Records:** Q2 and Q3 are computed from the main runs, with no extra model calls.

Model: `claude-haiku-5-5`, fixed. Expected cost is under €2, from P0's cost per run. Hard cap: €20. Paid runs happen on the maintainer's machine.

The API changes are chosen at calibration. `Retry-After` from milliseconds to seconds is the first candidate. The maintainer signs both versions of each lesson before calibration.

**Analysis:** differences paired by task, with a bootstrap over tasks **and** a within-task permutation test. A difference counts only if the interval excludes zero **and** p < 0.05. No results are shown on partial data.

## 6. Rules fixed in advance

- **Stop at calibration** if the outdated lesson does not cost at least 30 pp against the correct one. One revision of the API changes is allowed, then the study ends.
- **Defect** if G supplies an outdated lesson after withdrawal, or passes at least 10 pp less often than R-del. It is reported, fixed and rerun once.

| Result | Sentence it allows |
|---|---|
| G beats R-add by at least 15 pp, and the difference counts | "Superseding a wrong lesson was safer than adding a correction next to it, in our test" |
| G answers all of Q2, and Q3 has no unexpected miss | "Lesson use and withdrawal can be checked from signed records, and changes to those records show" |
| The signer does as well on R-del as on G | The sentence above must credit the signer, not the memory store |
| G ties with R-del on Q1 | We may **not** say that GRAFOMEM avoids wrong lessons better than well-kept retrieval |

Always "tamper-evident", never "tamper-proof". No comparison with a named vendor.

## 7. What this cannot show

- **Truth of the reports.** The signer signs what the runner reports and does not observe it (ADR-0022).
- **Finding copies.** If the wrong lesson was also paraphrased elsewhere, withdrawing one entry does not remove the copy, in any arm.
- **Changes during a session.** The lesson is always withdrawn between sessions.
- **Generality.** One model, small coding tasks, hand-written lessons.
- **How often people forget to delete.** R-del assumes that the operator finds and removes the right document. In practice that may be where retrieval fails, but this study does not measure it.

## Amendments

### Amendment 1 (2026-12-25, before any run)

What §5 left open for the calibration. The lessons were signed in #241.

- **Gate:** the 30 pp are pooled over the four API changes, as in P0's Amendment 2. The result per change is always reported next to it and does not decide.
- **"Correct lesson" arm:** the correction alone, in the same prompt slot, without retrieval. As in P0's calibration, it shows what the right text can do.
- **Corpus of arm S:** P0's corpus, without its texts on Parcelpost and Agendo, because this study defines those two APIs anew. The API references of the four APIs and the four old lessons are added. The top 5 per task are frozen in `retrieval/static.json`.
- **Tasks:** all 32 are generated and fixed now (8 calibration, 24 main). Tasks of one change differ in resource name, data and parameters, not in structure.
- **Limits per run** are P0's: 12 model responses and 60,000 tokens. Reaching either counts as a failure.
- **During the calibration** the runner shows progress but not whether a run passed.
- The main runner is built only if the calibration passes, and is merged before any main run.

### Amendment 2 (2026-12-25, after the calibration, before any main run)

**Calibration result:** the old lesson passed 0/16, no lesson 16/16, the correct lesson 16/16. That is 100 pp of harm, on each of the four changes. The gate passes. It cost €0.07.

**What changed in GRAFOMEM.** Preparing Q3 showed that the signer's chain was not signed: someone without the key could remove or swap entries, recompute the links, and pass our own verifiers. That would have been an unexpected miss. ADR-0023 (#243) fixes it before the main runs. The study therefore tests the fixed signer, and any write-up must say that the study's preparation found the flaw.

**What is fixed now**
- **Arm G** holds the whole corpus in GRAFOMEM's supersession store and returns its top 5, like the other arms. The stores run live on frozen embeddings.
- **G and R-del return the same documents in the same order on all 24 tasks.** Their prompts are identical, so any difference in Q1 between them is chance. The tie is known in advance.
- **R-add returns both versions on all 24 tasks.** Each correction says that the API changed, which makes this arm as strong as it can be.
- **Q3 uses two editors,** neither with the signing key. The *simple* one makes the edit. The *careful* one also recomputes everything that needs no key. Both count for "no unexpected miss".
- **Kept head:** the verifier is also run with a copy of the newest link, taken when the records are exported. A removed last entry should show only then.
- **Planted check:** in the main runs every use comes after the withdrawal, so "was it used after withdrawal?" always has the same answer for a correct system. A test therefore gives the verifier a planted system that keeps using the old lesson, and it must say so.
- **Order:** four runs at a time, in a shuffled order.
- **Sentences:** they follow from §6 as computed by the runner. If R-del with the signer does as well as G, the sentence credits the signer.

**Limit of the set-up:** the signer is a separate process with its own key, but it runs under the same user on the same machine as the runner.
