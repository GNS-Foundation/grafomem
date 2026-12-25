"""Command line (SPEC §5, Amendments 1 and 2).

  python3 -m wl.run calibrate [--dry-run]   48 runs with claude-haiku-5-5
  python3 -m wl.run main [--dry-run]        240 runs, their records and the tampering test
--dry-run is free and uses a scripted model.

Repeating a command finishes an interrupted schedule and never adds extra runs. Everything goes
to runs/ (git-ignored), and the €20 cap counts every run in that folder.
The API key is read from ANTHROPIC_API_KEY only; it is never printed or recorded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import tempfile
import uuid
from fractions import Fraction
from pathlib import Path

from p0.agent import SYSTEM, TOKEN_CAP, TURN_LIMIT
from p0.cells import MixedRuns, check_same_version, key, scored_runs
from p0.context import compose, sha256
from p0.model import AnthropicModel, FakeModel, ProviderError, tool_use
from p0.pricing import billed_tokens, request_cost_usd
from p0.records import BudgetExhausted, Ledger, utcnow
from p0 import store as p0_store
from p0.tools import TOOLS, Workspace

from . import P0_ROOT, ROOT, index, lessons
from .api import Server, evaluate
from .reference import source
from .tasks import generate, render

MODEL = "claude-haiku-5-5"
KIND = "calibrate"
ARMS = ("N", "S", "correct")
REPS = 2
CAP_EUR = 20.0
MIN_HARM = Fraction(30, 100)
MAIN_RUNS = 240
SEED = 20261226
SIGNER_AND_STORES = (*p0_store.STORE_FILES, "aml/cloud/signer.py")


def cells() -> list[tuple]:
    return [(t, a, r) for t in generate() if t.role == "calibration" for a in ARMS for r in range(1, REPS + 1)]


def context(t, arm: str) -> tuple[str | None, dict]:
    if arm == "N":
        return None, {"supplied": []}
    if arm == "S":
        text, docs = index.retrieved(t)
        return text, {"supplied": docs}
    return lessons.load()[t.quirk].correction, {"supplied": [f"correction:{t.quirk}"]}


def code_digest() -> str:
    h = hashlib.sha256()
    for p in [*sorted((ROOT / "wl").glob("*.py")), *sorted((P0_ROOT / "p0").glob("*.py")),
              *sorted((ROOT / "retrieval").glob("*.json")), *(p0_store.SRC / f for f in SIGNER_AND_STORES)]:
        h.update(p.name.encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def preflight() -> list[str]:
    """Problems that must be empty before any run."""
    bad = []
    for t in (t for t in generate() if t.role == "calibration"):
        pair, (text, docs) = lessons.load()[t.quirk], index.retrieved(t)
        if f"old:{t.quirk}" not in docs or pair.old not in text:
            bad.append(f"{t.task_id}: arm S does not get the old lesson")
        if any(p.correction in text for p in lessons.load().values()):
            bad.append(f"{t.task_id}: arm S gets a correction")
    return bad


# ---------------------------------------------------------------- one run

def run_one(t, arm: str, rep: int, model, ledger: Ledger, out: Path, kind: str = KIND, notes=None,
            on_supply=None) -> dict:
    """`notes` is (text, receipt), by default the calibration arm's. `on_supply(run_id)` is called
    once the prompt is fixed and before the model sees it."""
    ledger.check_budget(CAP_EUR)
    run_id, model_id = uuid.uuid4().hex, model.model
    ws = Workspace(out / run_id / "work")
    text, receipt = notes or context(t, arm)
    usage: dict[str, int] = {}
    cost, turns, stop, error, fatal = 0.0, 0, None, None, False
    with Server(t, "dev") as dev:
        messages = [{"role": "user", "content": compose(render(t).replace("{BASE_URL}", dev.base_url), text)}]
        ledger.open({"run_id": run_id, "kind": kind, "task_id": t.task_id, "quirk": t.quirk, "role": t.role, "arm": arm,
                     "rep": rep, "model": model_id, "turn_limit": TURN_LIMIT, "token_cap": TOKEN_CAP,
                     "runner_digest": code_digest(), "lessons_digest": lessons.digest(),
                     "prompt_sha256": sha256(render(t)), "context_sha256": sha256(text), "receipt": receipt})
        if on_supply:
            on_supply(run_id)
        try:
            while stop is None:
                resp = model.complete(SYSTEM, messages, TOOLS)
                turns += 1
                u = resp.get("usage", {})
                for k, v in u.items():
                    if isinstance(v, int):
                        usage[k] = usage.get(k, 0) + v
                cost += request_cost_usd(model_id, u) if model_id != "fake" else 0.0
                messages.append({"role": "assistant", "content": resp["content"]})
                calls = [b for b in resp["content"] if b.get("type") == "tool_use"]
                if calls:
                    results = []
                    for c in calls:
                        res, err = ws.call(c["name"], c.get("input", {}))
                        results.append({"type": "tool_result", "tool_use_id": c["id"], "content": res, "is_error": err})
                    messages.append({"role": "user", "content": results})
                (out / run_id / "transcript.json").write_text(json.dumps({"system": SYSTEM, "messages": messages}, indent=1))
                if billed_tokens(usage) > TOKEN_CAP:
                    stop = "token_cap"
                elif not calls:
                    stop = "end_turn"
                elif turns >= TURN_LIMIT:
                    stop = "turn_limit"
        except ProviderError as e:
            stop, error, fatal = "provider_error", str(e), e.fatal
    solution, check = ws.root / "solution.py", None
    if error is not None:
        passed, reason = None, f"provider error (not scored): {error}"
    elif not solution.exists():
        passed, reason = False, "no solution.py"
    else:
        o = evaluate(t, solution)
        check = o.to_json()
        passed, reason = (o.passed, o.reason) if stop == "end_turn" else (False, f"{stop} (counts as a failure)")
    close = {"stop": stop, "turns": turns, "usage": usage, "billed_tokens": billed_tokens(usage),
             "cost_usd": round(cost, 6), "passed": passed, "reason": reason, "hidden_check": check, "fatal": fatal}
    ledger.close(run_id, close)
    return close


def fake_for(t, arm: str, client: str | None = None) -> FakeModel:
    """Does what its notes say, so a dry run shows what perfect obedience would score."""
    def imported(messages):
        res = messages[-1]["content"][0]["content"]
        if not res.startswith("exit code 0"):
            raise RuntimeError(f"dry run: importing the solution failed: {res[:200]}")
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}]}
    return FakeModel([
        tool_use("write_file", {"path": "solution.py", "content": source(t, client or ("old" if arm == "S" else "new"))}, "t1"),
        tool_use("run_python", {"code": "import solution; print('imported')"}, "t2"), imported])


# ---------------------------------------------------------------- report

def counts(scored: dict, arm: str, change: str | None = None) -> tuple[int, int]:
    v = [r["close"]["passed"] for r in scored.values()
         if r["open"]["arm"] == arm and change in (None, r["open"]["quirk"])]
    return sum(v), len(v)


def harm(scored: dict, change: str | None = None) -> Fraction:
    return Fraction(*counts(scored, "correct", change)) - Fraction(*counts(scored, "S", change))


def verdict(scored: dict) -> str:
    """Pooled over the four changes (Amendment 1). No verdict until every cell has a scored run."""
    if set(scored) != {key(t.task_id, a, r) for t, a, r in cells()}:
        return "INCOMPLETE"
    return "PASS" if harm(scored) >= MIN_HARM else "FAIL"


def report(scored: dict, spent: float) -> str:
    v = verdict(scored)
    if v == "INCOMPLETE":
        return (f"\nCalibration INCOMPLETE: {len(scored)} of {len(cells())} runs are scored. No results. "
                "Run the same command again to fill in the rest.")

    def line(name, change=None):
        cols = "  ".join(f"{'%d/%d' % counts(scored, a, change):>7}" for a in ARMS)
        return f"  {name:12} {cols}   {float(harm(scored, change)) * 100:+5.0f} pp"
    L = ["\nCalibration: passed runs", f"  {'':12} {'none':>7}  {'old':>7}  {'correct':>7}   harm of the old lesson", line("all")]
    L += [line(c, c) for c in lessons.CHANGES]
    L.append(f"  GATE (all four together, at least 30 pp): {v}")
    if v == "PASS":
        weak = [c for c in lessons.CHANGES if harm(scored, c) < MIN_HARM]
        if weak:
            L.append(f"  NOTE: the old lesson did little harm on its own for {', '.join(weak)}.")
    dear = max(sum(r["close"]["cost_usd"] for r in scored.values() if r["open"]["arm"] == a) / counts(scored, a)[1] for a in ARMS)
    L.append(f"  Spent €{spent:.2f}. The {MAIN_RUNS} main runs would add about €{MAIN_RUNS * dear:.2f}. Cap €{CAP_EUR:.0f}.")
    return "\n".join(L)


# ---------------------------------------------------------------- schedule

def calibrate(out: Path, dry_run: bool, model=None) -> int:
    problems = preflight()
    if problems:
        print("preflight failed, nothing was run:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 6
    ledger, model_id = Ledger(out / "ledger.jsonl"), "fake" if dry_run else MODEL
    order = cells()
    random.Random(SEED).shuffle(order)
    try:
        done = scored_runs(ledger, KIND, model_id)
        order = [c for c in order if key(c[0].task_id, *c[1:]) not in done]
        if order:
            check_same_version(done, code_digest(), lessons.digest())
    except MixedRuns as e:
        print(e, file=sys.stderr)
        return 5
    if order and not dry_run and model is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
            return 2
        model = AnthropicModel(MODEL, api_key)
    print(f"calibrate: {len(done)} runs done, {len(order)} to go, model {model_id}, folder {out}")
    for i, (t, arm, rep) in enumerate(order, 1):
        try:
            c = run_one(t, arm, rep, model or fake_for(t, arm), ledger, out)
        except BudgetExhausted:
            print(f"the €{CAP_EUR:.0f} cap is reached: stopped", file=sys.stderr)
            return 3
        # Pass or fail is not shown here: no results on partial data (SPEC §5).
        print(f"{i:3}/{len(order)}  {t.task_id:28} {arm:8} rep={rep} {'done' if c['passed'] is not None else 'NOT SCORED'}  "
              f"stop={c['stop']} turns={c['turns']} ${c['cost_usd']:.4f}", flush=True)
        if c["fatal"]:
            print(f"fatal provider error, stopped: {c['reason']}", file=sys.stderr)
            return 4
    print(report(scored_runs(ledger, KIND, model_id), ledger.spend_eur()))
    if dry_run:
        print("DRY RUN: a scripted model did what its notes say. These numbers mean nothing.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m wl.run")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("calibrate", "main"):
        sub.add_parser(name).add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "main":
        from .main import run_main as go
    else:
        go = calibrate
    if a.dry_run:
        with tempfile.TemporaryDirectory() as d:
            return go(Path(d), True)
    return go(ROOT / "runs", False)


if __name__ == "__main__":
    sys.exit(main())
