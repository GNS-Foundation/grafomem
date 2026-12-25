"""Command line for P0 runs.

  python -m p0.run formation   --out DIR [--model M] [--dry-run]
      One A0 run on each of the 6 formation tasks.
  python -m p0.run a0-estimate --out DIR [--model M] [--dry-run]
      One A0 run on each of the 30 held-out tasks (SPEC §11 Amendment 1): a cheap
      estimate of headroom per quirk before the calibration gate. Not scored.
  python -m p0.run calibrate   --out DIR [--model M] [--dry-run]
      The calibration gate (SPEC §5, Amendment 2): cursor and idempotency, A0 vs oracle,
      5 tasks x 3 reps, 60 runs. Cells that already have a scored run are not run again, so
      repeating the command finishes an interrupted calibration and never adds extra reps.
  python -m p0.run main        --out DIR [--dry-run]
      The main runs (SPEC §4, §6, Amendment 3): 15 held-out tasks x A0-A4 x 3 reps, 225 runs.
  python -m p0.run q4          --out DIR [--dry-run]
      The scope runs: 6 out-of-scope tasks x A0, A3, A3-naive x 3 reps, 54 runs.
      Both use the model fixed in mainrun.py, refuse to start if a preflight check fails, and
      resume like calibrate.
  python -m p0.run status --out DIR
      Unclosed runs and spend against the €500 cap.

Order is shuffled with a recorded seed. A fatal provider error (bad key, no permission)
stops the schedule after that run. --dry-run uses a scripted fake model (no key, no spend).
The API key is read from ANTHROPIC_API_KEY only; it is never printed or recorded.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import uuid
from collections import defaultdict
from pathlib import Path

from . import calibrate, mainrun
from .agent import run_task
from .cells import MixedRuns, check_same_version, key, scored_runs
from .lessons import digest as lessons_digest
from .model import AnthropicModel, FakeModel, tool_use
from .pricing import CAP_EUR, CHECKPOINT_EUR
from .records import BudgetExhausted, Ledger, runner_digest, utcnow
from .reference import source
from .spec import generate

DEFAULT_MODEL = "claude-sonnet-5-5"
KINDS = {  # each kind lists its (task, arm, rep) cells
    "formation": lambda: [(t, "A0", 1) for t in generate() if t.role == "formation"],
    "a0-estimate": lambda: [(t, "A0", 1) for t in generate() if t.role == "heldout"],
    calibrate.KIND: calibrate.cells,
    mainrun.MAIN: lambda: mainrun.cells(mainrun.MAIN),
    mainrun.Q4: lambda: mainrun.cells(mainrun.Q4),
}
RESUMABLE = (calibrate.KIND, mainrun.MAIN, mainrun.Q4)


def _fake_for(spec) -> FakeModel:
    """Writes the quirk-aware reference solution, imports it, then stops. The import must
    succeed (exit code 0), so a broken sandbox import path shows up in a dry run."""
    def check_import(messages):
        res = messages[-1]["content"][0]["content"]
        if not res.startswith("exit code 0"):
            raise RuntimeError(f"dry run: importing solution failed: {res[:200]}")
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]}
    return FakeModel([
        tool_use("write_file", {"path": "solution.py", "content": source(spec, "aware")}, "t1"),
        tool_use("run_python", {"code": "import solution; print('imported')"}, "t2"),
        check_import,
    ])


def _report(kind: str, scored: dict, ledger: Ledger, out: Path) -> str:
    if kind == calibrate.KIND:
        return calibrate.report(scored, ledger.spend_eur())
    return mainrun.report(kind, scored, out)


def run_schedule(kind: str, out: Path, model_id: str, dry_run: bool, seed: int, model_factory=None) -> int:
    order = KINDS[kind]()
    random.Random(f"{seed}:{kind}").shuffle(order)  # shuffling cells interleaves the arms in time
    ledger = Ledger(out / "ledger.jsonl")
    ledger_model = "fake" if dry_run else model_id

    if kind in (mainrun.MAIN, mainrun.Q4):
        problems = mainrun.preflight()
        if problems:
            print("preflight failed, nothing was run:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 6
    if kind in RESUMABLE:
        try:
            done = scored_runs(ledger, kind, ledger_model)
            order = [(t, a, r) for t, a, r in order if key(t.task_id, a, r) not in done]
            if order:
                check_same_version(done, runner_digest(), lessons_digest())
        except MixedRuns as e:
            print(e, file=sys.stderr)
            return 5
        if done:
            print(f"{len(done)} cells already have a scored run; {len(order)} left")
        if not order:
            print(_report(kind, done, ledger, out))
            return status(out)
    sched_id = uuid.uuid4().hex
    (out / f"schedule-{sched_id}.json").write_text(json.dumps({
        "schedule_id": sched_id, "kind": kind, "created_utc": utcnow(), "seed": seed,
        "model": ledger_model, "order": [(t.task_id, a, r) for t, a, r in order]}, indent=1))
    model = None
    if model_factory is not None:
        model = model_factory()
    elif not dry_run:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
            return 2
        model = AnthropicModel(model_id, api_key)
    print(f"{kind} schedule {sched_id}: {len(order)} runs, model {ledger_model}, out {out}")
    by_quirk = defaultdict(list)
    for t, arm, rep in order:
        m = _fake_for(t) if (dry_run and model_factory is None) else model
        try:
            r = run_task(t, arm, rep, m, ledger, out, schedule_id=sched_id, kind=kind)
        except BudgetExhausted as e:
            print(e, file=sys.stderr)
            return 3
        mark = {True: "PASS", False: "FAIL", None: "INFRA"}[r.passed]
        print(f"{mark:5} {t.task_id:28} {arm:8} rep={rep} stop={r.stop:14} turns={r.turns:2} tokens={r.billed_tokens:6} "
              f"${r.cost_usd:.4f}  {r.reason[:70]}")
        if r.passed is not None:
            by_quirk[t.quirk].append(r.passed)
        if r.fatal:
            print("\nfatal provider error: stopping the schedule (check the API key / permissions)", file=sys.stderr)
            status(out)
            return 4
    if kind in RESUMABLE:
        print(_report(kind, scored_runs(ledger, kind, ledger_model), ledger, out))
        if dry_run:
            print("DRY RUN: the fake model always writes the correct solution, so these results mean nothing.")
    elif by_quirk:
        print("\nA0 pass rate by quirk (not scored; gate band is 10–60%):")
        for q, v in sorted(by_quirk.items()):
            print(f"  {q:14} {sum(v)}/{len(v)}")
    return status(out)


def status(out: Path) -> int:
    ledger = Ledger(out / "ledger.jsonl")
    runs = ledger.runs()
    unclosed = [r["open"]["run_id"] for r in runs if r["close"] is None]
    spend = ledger.spend_eur()
    print(f"\n{len(runs)} runs, {len(unclosed)} not observed (no close record), "
          f"spend €{spend:.4f} of €{CAP_EUR:.0f} (checkpoint €{CHECKPOINT_EUR:.0f})")
    for rid in unclosed:
        print(f"  not observed: {rid}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m p0.run")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for kind in KINDS:
        f = sub.add_parser(kind)
        f.add_argument("--out", type=Path, required=True)
        if kind in (mainrun.MAIN, mainrun.Q4):
            f.set_defaults(model=mainrun.MODEL)  # fixed by the spec, so not an option
        else:
            f.add_argument("--model", default=DEFAULT_MODEL)
        f.add_argument("--dry-run", action="store_true")
        f.add_argument("--seed", type=int, default=20261203)
    s = sub.add_parser("status")
    s.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd in KINDS:
        return run_schedule(a.cmd, a.out, a.model, a.dry_run, a.seed)
    return status(a.out)


if __name__ == "__main__":
    sys.exit(main())
