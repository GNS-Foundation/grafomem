"""Command line for P0 runs.

  python -m p0.run formation --out DIR [--model claude-sonnet-5-5] [--dry-run]
      One A0 run on each of the 6 formation tasks, in a recorded random order.
      --dry-run uses a scripted fake model (no API key, no spend).
  python -m p0.run status --out DIR
      Per-run table, unclosed runs, and spend against the €500 cap.

The API key is read from the ANTHROPIC_API_KEY environment variable only; it is never
printed or written to any record.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import uuid
from pathlib import Path

from .agent import run_task
from .model import AnthropicModel, FakeModel, tool_use
from .pricing import CAP_EUR, CHECKPOINT_EUR
from .records import BudgetExhausted, Ledger, utcnow
from .reference import source
from .spec import generate

DEFAULT_MODEL = "claude-sonnet-5-5"


def _fake_for(spec) -> FakeModel:
    """Writes the quirk-aware reference solution, runs it once, then stops."""
    return FakeModel([
        tool_use("write_file", {"path": "solution.py", "content": source(spec, "aware")}, "t1"),
        tool_use("run_python", {"code": "import solution; print('imported')"}, "t2"),
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]},
    ])


def formation(out: Path, model_id: str, dry_run: bool, seed: int) -> int:
    tasks = [t for t in generate() if t.role == "formation"]
    order = tasks[:]
    random.Random(seed).shuffle(order)
    ledger = Ledger(out / "ledger.jsonl")
    sched_id = uuid.uuid4().hex
    (out / f"schedule-{sched_id}.json").write_text(json.dumps({
        "schedule_id": sched_id, "kind": "formation", "created_utc": utcnow(), "seed": seed,
        "model": "fake" if dry_run else model_id, "order": [(t.task_id, "A0", 1) for t in order]}, indent=1))
    if not dry_run:
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
            return 2
        model = AnthropicModel(model_id, key)
    print(f"schedule {sched_id}: {len(order)} runs, model {'fake' if dry_run else model_id}, out {out}")
    for t in order:
        m = _fake_for(t) if dry_run else model
        try:
            r = run_task(t, "A0", 1, m, ledger, out, schedule_id=sched_id)
        except BudgetExhausted as e:
            print(e, file=sys.stderr)
            return 3
        mark = {True: "PASS", False: "FAIL", None: "INFRA"}[r.passed]
        print(f"{mark:5} {t.task_id:28} stop={r.stop:12} turns={r.turns:2} tokens={r.billed_tokens:6} "
              f"${r.cost_usd:.4f}  {r.reason[:70]}")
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
    f = sub.add_parser("formation")
    f.add_argument("--out", type=Path, required=True)
    f.add_argument("--model", default=DEFAULT_MODEL)
    f.add_argument("--dry-run", action="store_true")
    f.add_argument("--seed", type=int, default=20261203)
    s = sub.add_parser("status")
    s.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "formation":
        return formation(a.out, a.model, a.dry_run, a.seed)
    return status(a.out)


if __name__ == "__main__":
    sys.exit(main())
