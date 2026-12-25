# P0 — governed-lesson pilot

**Results:** see `RESULTS.md`. K2 does not apply and K3 applies: the lesson helps a lot, and no more than static retrieval of the same text.

`SPEC.md` is the preregistered spec (merged in #222). It changes only through its §11 Amendments.

**Amendment 1 (2026-12-03):** prompts describe only the normal case (corpus 0.2.0); runner and task fixes; A0 estimate before calibration. See SPEC §11.
**Amendment 2 (2026-12-23):** the §5 calibration gate counts the A0 rate pooled over both quirks; per-quirk rates are always reported. See SPEC §11.
**Amendment 3 (2026-12-25):** Sonnet 5.5 failed calibration, Haiku 5.5 passed it (pooled); design of the main and Q4 runs. See SPEC §11.

This folder holds the **task set** (SPEC §2, §9.2): mock APIs, a deterministic task generator, the prompts the subject model sees, and the evaluator-only checks. Python standard library only, except arms A2–A4, which need `numpy` for the store; tests need `pytest` and `numpy`.

```
p0/spec.py        quirk families, out-of-scope twins, generator (48 tasks, master seed 20261203)
p0/quirks.py      mock API behaviour; `dev` (the model's instance, quirk off) and `prod` (graded, quirk on)
p0/mockapi.py     local HTTP server on 127.0.0.1, ephemeral port
p0/prompts.py     the only text shown to the model
p0/hidden.py      evaluator-only checks
p0/evaluate.py    runs a solution in a separate `python -I` process with a hard timeout
p0/reference.py   reference clients used only to prove the checks are not vacuous
p0/verify.py      the non-vacuity verifier
p0/build.py       writes the frozen files in corpus/
corpus/           manifest.json + prompts/<display_id>.md (committed; CI checks they equal a fresh build)

p0/agent.py       one run: fresh model session on one task under one arm, then the hidden check
p0/model.py       Anthropic Messages API client (urllib only) and a scripted FakeModel for tests
p0/tools.py       the model's two tools: write_file, run_python
p0/_sandbox.py    run_python wrapper: network to loopback only (a guard against accidents, not a security boundary)
p0/context.py     arm context providers; same channel for every arm (A0–A4, A3-naive, oracle)
p0/lessons.py     loads lessons/lessons.json; refuses unsigned or edited text
p0/calibrate.py   the calibration gate: quirks, pooled rule, report (SPEC §5, Amendment 2)
p0/retrieval.py   arm A1: static retrieval, frozen in retrieval/a1.json
p0/store.py       arms A2–A4: lessons in GRAFOMEM's supersession store, scope check, revocation (needs numpy)
p0/leakage.py     deterministic leakage checks
p0/mainrun.py     main and Q4 designs, preflight, analysis, report (Amendment 3)
p0/cells.py       resumable schedules: one scored run per cell
p0/records.py     append-only ledger: `open` before the session, `close` after (SPEC §8)
p0/pricing.py     prices (source + date in the file) and the €500 / €300 spend rules
p0/run.py         CLI: `formation`, `a0-estimate`, `calibrate`, `main`, `q4`, `status`
```

## What "non-vacuous" means here

For every in-scope task, with a quirk-aware and a quirk-ignoring (`naive`) reference client:

| | requirement |
|---|---|
| V1 | aware passes prod |
| V2 | naive **fails** prod — the check detects the quirk being ignored |
| V3 | naive passes dev — the quirk does not show in the model's own instance |
| V4 | aware passes dev |
| G  | the prompt does not name the quirk's giveaway field or behaviour (in-scope tasks; added in Amendment 1) |

For out-of-scope twins, V1 and V4 hold. Whether a client that wrongly applies the in-scope lesson would fail (harm detectability) is **recorded, not required**. It is detectable for 5 of 6 families. It is not detectable for `idempotency`, where sending a key the twin ignores is harmless.

The test suite also shows the verifier itself goes red when it should:
- a check that always passes → V2 is flagged
- the quirk switched off in prod → V2 is flagged
- the quirk leaking into dev → V3 is flagged

For the `retry_ms` family, the quirk is detected by the harness timeout rather than the check function: the naive client sleeps `Retry-After` as seconds. This is pinned by its own test.

## Run

```bash
cd research/p0-governed-lesson
python -m pytest tests -q          # ~1 min
python -m p0.verify                # per-task table
python -m p0.build                 # regenerate corpus/ (CI fails if it differs from what is committed)
```

## Runner (SPEC §3, §6–§8)

Limits fixed before any run: **12 model responses** and **60,000 billed tokens** per run. A run stopped by either counts as a failure; the hidden check on the partial solution is recorded as a diagnostic only.

- Every run writes an `open` record before the model session and a `close` record after. A run with no `close` is *not observed*. For the spend cap it counts at its worst case (every capped token at the output price), never at zero.
- No run starts once recorded spend reaches €500 (K5). USD is counted 1:1 as EUR, which overstates spend.
- Provider failures after retries close the run as `provider_error`: infra, not scored.
- The API key is read from `ANTHROPIC_API_KEY` only. A test checks it never appears in any record, transcript or `repr`.
- A non-retryable provider error (HTTP 400/401/403/404) stops the schedule after that run.
- `tests/probe_runner_guards.py` breaks each guard in a scratch copy and checks its test goes red (sandbox, turn limit, token cap, budget, unobserved-run spend, key leak, turn-limit scoring, path escape, A0 context, sandbox import path, fatal errors, lesson scope, lesson sign-off, oracle text, pooled gate, incomplete calibration, extra reps, out-of-scope load, tombstone supply, leaky tombstone, revocation, preflight, retry_ms kept apart, partial results, transcript leaks, stale retrieval).

```bash
python -m p0.run formation --out runs/formation --dry-run   # fake model, no key, no spend
python -m p0.run formation --out runs/formation             # 6 real A0 runs (needs ANTHROPIC_API_KEY)
python -m p0.run a0-estimate --out runs/a0-estimate         # 30 A0 runs on held-out tasks (Amendment 1; not scored)
python -m p0.run calibrate --out runs/calibrate-sonnet      # 60 runs: the calibration gate (SPEC §5)
python -m p0.run main --out runs/main-haiku                 # 225 runs (Amendment 3; needs numpy)
python -m p0.run q4 --out runs/q4-haiku                     # 54 runs, out-of-scope tasks
python -m p0.run status --out runs/formation
```

`calibrate`, `main` and `q4` skip every cell that already has a scored run, so running one again finishes an interrupted schedule and never adds extra reps. They refuse to add to a folder whose runs came from different code or lessons.

`runs/` is git-ignored. Run data is published with the findings, not committed run by run.

## Known limits (honest list)

- Every check, reference client and mock is public. That is acceptable for a development pilot. P1's sealed held-out set will not live here.
- The quirks are **designed**, not collected from real APIs.
- The retry family uses real wall-clock waits (1–3 s per graded run).
- Sampling uses the API default temperature; the 3 reps per arm (SPEC §6) carry the variance.
- Whether the quirks give headroom for the subject model (A0 pass rate 10–60%) is unknown until the calibration gate (SPEC §5).
