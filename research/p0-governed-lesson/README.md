# P0 — governed-lesson pilot

`SPEC.md` is the preregistered spec (merged in #222). It changes only through its §11 Amendments.

This folder holds the **task set** (SPEC §2, §9.2): mock APIs, a deterministic task generator, the prompts the subject model sees, and the evaluator-only checks. Python standard library only; tests need `pytest`.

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
```

## What "non-vacuous" means here

For every in-scope task, with a quirk-aware and a quirk-ignoring (`naive`) reference client:

| | requirement |
|---|---|
| V1 | aware passes prod |
| V2 | naive **fails** prod — the check detects the quirk being ignored |
| V3 | naive passes dev — the quirk does not show in the model's own instance |
| V4 | aware passes dev |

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

## Known limits (honest list)

- Every check, reference client and mock is public. That is acceptable for a development pilot. P1's sealed held-out set will not live here.
- The quirks are **designed**, not collected from real APIs.
- The retry family uses real wall-clock waits (1–3 s per graded run).
- Whether the quirks give headroom for the subject model (A0 pass rate 10–60%) is unknown until the calibration gate (SPEC §5).
