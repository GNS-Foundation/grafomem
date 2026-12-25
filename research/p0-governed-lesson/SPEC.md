# P0 — Does a governed lesson change agent behavior, and can it be withdrawn?

**Status:** Frozen for P0 on merge. Any later change goes through a visible amendment in §11 — this file is never edited silently.
**Kind:** development pilot. It estimates effect sizes, variance and cost, and decides whether a preregistered confirmatory study (P1) is worth running. It is **not** confirmatory, and no external performance claim may be made from it.
**Why it is here:** the GRAFOMEM benchmark measures memory stores with no LLM in the loop; the paper's future work names "scoring agent task success on top of the memory layer" as the open gap. P0 is the first step on that gap.
**What this commit preregisters:** questions, arms, model, metrics and kill criteria — **before any run**.

---

## 1. Questions

| # | Question |
|---|---|
| Q0 | Does the task family have headroom (no ceiling/floor)? |
| Q1 | Does a delivered lesson improve a fresh session over no state? |
| Q2 | Does the governed lesson beat **strong static retrieval of the same content**? |
| Q3 | After revocation, does behavior return to baseline, with zero deterministic leakage? |
| Q4 | Is a lesson kept out of tasks where it does not apply? |

Q3 and Q4 test governance properties and are informative even if Q2 is null.

## 2. Task family — "quirky API clients"

Small coding tasks: write a client function against a **local mock HTTP API** with one non-obvious convention ("quirk"). Scoring is a set of hidden deterministic tests run offline against the mock. No network, no LLM judge.

Quirks must not be inferable from the API surface (field names, error text) alone.

Candidate quirks (6, finalised at the calibration gate):
1. Opaque cursor pagination (cursor is not a page number)
2. `Retry-After` in a non-standard unit
3. Idempotency key required on POST retries
4. Local-time date strings with a separate tz field
5. Soft-deleted records returned unless a filter flag is set
6. Partial-success batch responses (HTTP 200 with per-item errors)

Per quirk: 1 **formation** task (source of the lesson, never scored), 5 **held-out** tasks (same quirk, different surface and naming), 2 **out-of-scope** tasks (similar API, no quirk). Total scored: 30 held-out + 12 out-of-scope.

## 3. Model

- **Subject model:** `claude-sonnet-5-5`. Per the provider's documentation this ID maps to one fixed snapshot; weights do not change under it.
- **Serving drift:** the provider notes that routing and sampling infrastructure can change under a fixed ID. Mitigation: arm order is randomised and interleaved in time; every run logs a UTC timestamp; all arms of a task run within the same day.
- **Preregistered fallback:** if calibration (§5) finds A0 pass rate > 60% after one quirk adjustment, the subject model switches to `claude-haiku-5-5` and calibration reruns. This is the only permitted model change.
- **Lesson authorship:** lessons are written by an AI assistant to a fixed template (§4.1) and each is signed off by the maintainer before admission. Because the subject model and the author share a model family, P0 makes no claim that results transfer to other models.

## 4. Arms

All arms share model, tools, system prompt, turn limit and token budget. Only the context the runtime supplies differs.

| Arm | Context supplied | Purpose |
|---|---|---|
| **A0 none** | nothing | baseline |
| **A1 retrieval** | top-k from a manual corpus via `vector_only` (BGE); the corpus contains **every lesson text verbatim** plus API docs and distractors | strong static retrieval, content-matched |
| **A2 sham** | lesson-length, true but non-useful text through the **same loader and presentation path as A3** | controls for "any injected note helps" |
| **A3 governed** | the admitted, scope-matched lesson, with an application receipt | treatment |
| **A4 revoked** | A3's lesson admitted, applied once, then revoked (§4.2) before evaluation | Q3 |

Q4 runs A0 and A3 on out-of-scope tasks: the correct outcome is that the lesson is not loaded and the receipt records it as ineligible. Diagnostic **A3-naive** force-loads it anyway to measure harm.

### 4.1 Lesson formation and template

Hand-authored from the formation-task failure, then admitted through a validator step. Template fields: `quirk_id`, `scope` (API family), `statement` (≤ 80 words, imperative), `evidence_ref` (formation-task run ID). P0 therefore makes **no "the model learned" claim**.

### 4.2 Revocation mapping (R1)

Revocation = `supersede(old_ref, tombstone)` under `SUPERSESSION_CHAIN` (`src/aml/backends/interface.py`). History stays in `audit()`; the lesson must not come back from `retrieve()` — the property the conformance suite already checks for superseded versions.

- **Tombstone rule:** the tombstone contains **no lesson text** — only `revoked:<lesson_id>`. Otherwise the tombstone itself would carry the lesson back into context.
- **Non-vacuity probe:** a deliberately leaky tombstone (containing the lesson statement) must be **caught** by the leakage check before any A4 run is trusted.
- **Optional sub-arm A4-del:** revocation by `delete(ref)` under `HARD_DELETE`, deterministic leakage check only. Revocation and erasure are reported separately; they are not the same property.

### 4.3 Scope enforcement — caller-enforced in P0

The GMP interface has no scope capability; `retrieve()` has no metadata filter. In P0, scope is enforced **by the loader (caller), not the store**, and every Q4 result is labelled caller-enforced. A store-enforced scope would be a GMP spec change and is out of scope for P0.

## 5. Calibration gate (Q0, runs first)

2 quirks × 5 tasks, arms A0 and *oracle* (lesson pasted into the prompt), 3 reps.
Proceed only if **A0 pass rate is 10–60%** and **oracle ≥ A0 + 30 pp**. Otherwise adjust quirks once (or apply the §3 model fallback); if it fails a second time → stop (K1).

**Cost checkpoint:** the calibration report states measured billed tokens per run (input / cached input / output) and re-projects full pilot cost. If the projection exceeds €300, stop for a maintainer decision before the main runs.

## 6. Metrics

- **Primary:** held-out task pass rate (all hidden tests pass), per arm.
- **Governance (deterministic):** revocation leakage (revoked lesson text or ID in any A4 context — must be 0); receipt completeness (every A3 run has a receipt naming what was supplied and why); scope correctness (lesson not loaded out of scope).
- **Behavioral governance:** A4 vs A0 pass rate; A3-naive harm on out-of-scope tasks.
- **Secondary:** tokens, turns, turn-limit hits, cost per run.

**Analysis:** paired by task; paired bootstrap (10k resamples) on arm differences, per `docs/03-eval-metrics.md`. 3 reps per task per arm. Turn-limit hits count as failures and are reported separately per arm.

**Size:** 30 × 5 × 3 = 450 main runs, ~72 Q4 runs, ~60 calibration runs — ~580 total.

## 7. Kill criteria (fixed before any run)

- **K1** — calibration fails twice → stop; report "task family not informative".
- **K2** — A3 − A0 < 15 pp → no delivery effect worth pursuing; report the bounded null.
- **K3** — A3 − A1 CI includes 0 and point estimate < 5 pp → conclusion is "useful information, not adaptive advantage"; the performance question closes, Q3/Q4 continue.
- **K4** — any deterministic revocation leakage, or a lesson loaded out of scope → the governance property fails; recorded as a defect, fixed, Q3/Q4 rerun once.
- **K5** — cumulative spend reaches €500 → stop and report what is in hand. Spend is summed from API usage fields per run, not estimated.

**Go to P1** only if K2 passes **and** either A3 > A1 under K3, or Q3/Q4 are clean and merit a sealed confirmatory test. P1's sealed held-out set will **not** live in this public repository.

## 8. Run records

Every run writes a record **from the runner, before and after the model session**: model ID, arm, task, rep, UTC timestamps, context hash, receipt, tokens, cost, outcome. A run without a closing record counts as *not observed*, never as a zero.

## 9. Deliverables

1. This spec (merged = preregistered).
2. Mock API, task generator, hidden tests — deterministic, seeded, offline. Non-vacuity: each hidden test fails on a quirk-ignoring reference solution and passes on a quirk-aware one.
3. Runner with arms as context providers behind one interface.
4. Calibration report → maintainer go/no-go.
5. Findings in the F-format of `docs/03-eval-metrics.md`, plus an independent recomputation pass.

## 10. What P0 cannot claim

- That the model "learned" — lessons are hand-authored.
- Generality — one model, one task family, development data only.
- A confirmatory effect size — P0 numbers are for planning P1 only.
- Store-enforced scope — scope is caller-enforced in P0.
- Anything about cross-model transfer, export/reload or identity continuity.

## 11. Amendments

*Each amendment is dated, states what changed, why, and whether any run had already happened.*

### Amendment 1 — 2026-12-03: quirk visibility, two runner fixes, one task fix

**Runs before this amendment:** 6 formation runs, arm A0, `claude-sonnet-5-5`, schedule `d4146e28…`, €0.28 in total. 5 passed and 1 failed (`retry_ms`). Separately, 6 runs closed as `provider_error` (HTTP 401, wrong key stored; €0) and 6 dry runs with the fake model. **None of these runs is scored.** Their ledgers and transcripts are kept and will be published with the findings.

**What the formation transcripts showed:** in the 5 passing runs the model used the very field the prompt documented: `next_cursor`, `deleted_at`, the meaning of `tz`, per-item `ok`, and the "retry on 5xx" advice. The non-vacuity checks (V1–V4) proved that each quirk does not *trigger* on the dev instance. They did not check whether the *prompt* gives the fix away. That gap is a design error in the task set, not a property of the model.

**What changed**

1. **Prompts describe only the normal case** (corpus `p0-corpus-0.2.0`). For in-scope tasks the prompt no longer names the field or behaviour that reveals the fix. The field may still appear, unexplained, in dev responses.

   | quirk | removed from the prompt |
   |---|---|
   | cursor | the `cursor` parameter and `next_cursor` |
   | local_tz | the `tz` field and its meaning |
   | soft_delete | the `deleted_at` field |
   | partial_batch | the item fields of `results` (`index`, `ok`, `error`) |
   | idempotency | "the gateway occasionally returns transient 5xx; clients should retry" (both in-scope and out-of-scope, for parity) |
   | retry_ms | nothing |

   A test now fails if an in-scope prompt names its quirk's giveaway. It was shown to fail on the 0.1.0 wording.
2. **Task fix, retry_ms:** the dev instance exposed no valid id, so the model could not see a real record. The prompt now names one id that exists on dev.
3. **Runner fix:** `run_python` runs with `python -I`, which left the working directory off the import path, so `import solution` failed. This cost a turn in 5 of 6 formation runs. The sandbox now restores the working directory on the import path. The dry run now fails if the import fails.
4. **Runner fix:** a non-retryable provider error (HTTP 400/401/403/404) stops the schedule after the run in which it happened.
5. **Records:** every run's `open` record carries `prompt_sha256`, the hash of the exact prompt before the dev URL is filled in.
6. **A0 estimate (new, before the calibration gate):** 30 runs, one per held-out task, arm A0, 1 rep (`python -m p0.run a0-estimate`). **Not scored.** It is used only to see which quirks have headroom, and its results are reported before calibration.

**What did not change:** quirk behaviour on the graded instance, the hidden checks, arms, metrics, model, limits, budget and kill criteria.

**Against §5:** this amendment **is the one permitted quirk adjustment**. If calibration then finds A0 above 60%, the next step is the §3 model fallback. If calibration fails a second time, K1 applies. Dropping quirks from the set (§2) or any further change to how visible a quirk is would each need its own amendment, recorded as such.

### Amendment 2 — 2026-12-23: §5 counts the pooled A0 rate

**Runs before this amendment:** no calibration run. The A0 results below were known, and none of them is scored.

| runs (corpus 0.2.0, arm A0) | model | schedules | cursor | idempotency | cost |
|---|---|---|---|---|---|
| A0 estimate, 30 held-out tasks | `claude-sonnet-5-5` | 1 | 5/5 | 5/5 | €1.01 |
| A0 estimate, 30 held-out tasks | `claude-haiku-5-5` | 3 | 11/15 | 1/15 | €0.22 |
| formation, 6 tasks | `claude-sonnet-5-5` | 2 | 1/2 | 2/2 | €0.43 |
| formation, 6 tasks | `claude-haiku-5-5` | 2 | 2/2 | 0/2 | €0.03 |

One schedule per row was planned. The extra schedules are unplanned repeats and are reported as such.

**What was ambiguous:** §5 says "proceed only if A0 pass rate is 10–60% and oracle ≥ A0 + 30 pp" over 2 quirks × 5 tasks. It does not say whether the rates are pooled over both quirks or must hold for each quirk.

**What is decided**

1. **The gate uses pooled rates.** One A0 rate and one oracle rate, each over its 30 runs (2 quirks × 5 tasks × 3 reps). Both ends of the band are included.
2. **The per-quirk rates are always reported next to the pooled result.** If the pooled gate passes and a quirk would not pass on its own, the calibration report says so.
3. **The calibration quirks are `cursor` and `idempotency`**, the two nearest the band in the estimates. They are fixed in the code, not a command-line option.
4. **No verdict on partial data.** The gate reports a result only when all 60 cells have a scored run. An infra failure or an unobserved run is run again; a cell with a scored run is not.

**This choice was made after seeing the estimates, and they favour it.** On Haiku's estimate the pooled A0 rate is 12/30 = 40%, inside the band, while cursor (73%) and idempotency (7%) are each outside it. The per-quirk reading would probably have failed. The reasons for pooling are that it is the literal reading of a single "A0 pass rate", and that a quirk near 0% that a lesson fixes is a valid test of delivery. The reason against it is that pooling can average a quirk that is too easy with one that is too hard, which is why item 2 is mandatory.

**Lessons (§4.1):** `lessons/lessons.json` holds three lessons and their shams (arm A2), signed off by the maintainer on 2026-12-12: `cursor`, `idempotency`, `retry_ms`. `local_tz`, `partial_batch` and `soft_delete` have no lesson, because neither model failed their formation task on corpus 0.2.0.

**What did not change:** the thresholds (10–60%, 30 pp), the tasks, metrics, budget, kill criteria, and the order in §3 and §5: Sonnet first, then the Haiku fallback, then K1.

**Still open, each needing its own amendment before the main runs:** which quirks the main runs use, since three have no lesson; and whether a quirk at 0% without help (`retry_ms`) can be used.

### Amendment 3 — 2026-12-25: calibration result, and the design of the main runs

**Runs before this amendment:** the two calibrations below, and the unscored runs listed in Amendments 1 and 2. **No main run and no Q4 run.** Total spend so far: €3.92.

| calibration (A0 vs oracle, 60 runs each) | pooled A0 | pooled oracle | gate | cursor A0 → oracle | idempotency A0 → oracle | cost |
|---|---|---|---|---|---|---|
| `claude-sonnet-5-5`, 2026-12-24 | 23/30 = 77% | 30/30 | **FAIL** | 8/15 → 15/15 | 15/15 → 15/15 | €1.83 |
| `claude-haiku-5-5`, 2026-12-25 | 12/30 = 40% | 30/30 | **PASS** | 11/15 → 15/15 | 1/15 → 15/15 | €0.13 |

The Haiku pass depends on pooling (Amendment 2): neither quirk passes on its own. Any report of the main runs says so. Three of Haiku's four cursor failures without help were on one task, so the reps are not independent evidence.

**What is decided, before any main run**

1. **Subject model:** `claude-haiku-5-5`, by the §3 fallback. It is fixed in the code.
2. **Quirks.** `cursor` and `idempotency` (10 held-out tasks) decide K2 and K3. `retry_ms` (5 tasks) runs in the same schedule and is **reported apart**: it was not calibrated and scored 0/15 without help on Haiku, so counting it would inflate the headline. `local_tz`, `partial_batch` and `soft_delete` have no lesson and are not run.
3. **Size.** Main: 15 tasks × A0–A4 × 3 reps = 225 runs, of which 150 decide K2 and K3. Q4: 6 out-of-scope tasks × A0, A3, A3-naive × 3 reps = 54 runs. This replaces the ~580 of §6. With 10 tasks, small differences between arms will stay unresolved.
4. **A1 corpus and k.** The three lessons verbatim, one API doc per API family (12) and 12 general notes. The query is the full task prompt, k = 5. The retrieval is done once and frozen in `retrieval/a1.json`, so A1's contexts are fixed before any run. A first version (k = 3, shams included in the corpus) did not retrieve the lesson on 5 of the 15 tasks. It was changed before any model run, in the direction that makes the baseline stronger: A1 now gets the lesson on all 15.
5. **A2, A3 and A4** use GRAFOMEM's `SUPERSESSION_CHAIN` reference backend and one loader. The loader selects by scope, so ranking plays no part. A tombstone is never supplied to the model, because it names the lesson and §6 counts the id as leakage.
6. **Leakage check:** the lesson id, or any six consecutive words of the lesson, in what `retrieve()` still returns after revocation (text only; the tombstone may name the id) and in the prompt that was sent. The leaky-tombstone probe of §4.2 runs before every main and Q4 schedule, which refuses to start if the probe is not caught.
7. **Analysis:** pass rates per task over 3 reps, then a paired bootstrap that resamples **tasks** (10,000 resamples, fixed seed, 95% percentile interval). No result is shown until every cell has a scored run.

**What follows from the design, stated before the runs**

- **A3's prompt is identical to the oracle's**, which scored 30/30. A3 is therefore expected near 100%, and K2 is unlikely to apply. The new information is in A3 against A1 and A2, and in A4 and Q4.
- **A1 contains the same lesson among four other texts.** A3 − A1 therefore measures the effect of delivering the lesson without noise. If A1 is also near 100%, K3 applies.
- **A4's prompt is identical to A0's, and so is A3's on out-of-scope tasks.** The deterministic checks carry Q3 and the scope claim of Q4. The pass rates there can only show sampling noise and are reported as such.

**Not built:** the optional sub-arm A4-del (§4.2).

**What did not change:** the K1–K5 thresholds, tasks, prompts, lessons, metrics, limits and budget.
