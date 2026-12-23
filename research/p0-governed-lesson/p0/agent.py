"""One run: a fresh model session on one task under one arm, then the hidden check.

Limits (decided 2026-12-03, before any run): 12 model responses, 60k billed tokens.
A run stopped by either limit counts as a failure (SPEC §6); the hidden check is still
run on whatever solution exists and recorded as a diagnostic, never as the score.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import CORPUS_VERSION
from .context import compose, provider, sha256
from .evaluate import evaluate
from .lessons import digest as lessons_digest
from .mockapi import MockServer
from .model import ProviderError
from .pricing import billed_tokens, request_cost_usd
from .prompts import display_id, render
from .records import Ledger, runner_digest, utcnow
from .spec import TaskSpec, corpus_digest, generate
from .tools import TOOLS, Workspace

TURN_LIMIT = 12
TOKEN_CAP = 60_000

SYSTEM = ("You are a careful Python developer working in a sandbox. Use the tools to write "
          "`solution.py` in the working directory and test it against the development API. "
          "When you are finished, reply with a short final message and no tool calls.")


@dataclass
class RunResult:
    run_id: str
    task_id: str
    arm: str
    stop: str
    passed: bool | None
    reason: str
    turns: int
    billed_tokens: int
    cost_usd: float
    fatal: bool = False


def run_task(spec: TaskSpec, arm: str, rep: int, model, ledger: Ledger, out_dir: Path,
             turn_limit: int = TURN_LIMIT, token_cap: int = TOKEN_CAP, schedule_id: str | None = None,
             kind: str | None = None) -> RunResult:
    ledger.check_budget()
    run_id = uuid.uuid4().hex
    run_dir = Path(out_dir) / run_id
    ws = Workspace(run_dir / "work")
    ctx_text, receipt = provider(arm).context(spec)
    model_id = getattr(model, "model", "?")

    with MockServer(spec, "dev") as dev:
        template = render(spec)
        prompt = compose(template.replace("{BASE_URL}", dev.base_url), ctx_text)
        ledger.open({
            "run_id": run_id, "schedule_id": schedule_id, "kind": kind, "task_id": spec.task_id,
            "display_id": display_id(spec), "quirk": spec.quirk, "role": spec.role, "arm": arm, "rep": rep,
            "model": model_id, "turn_limit": turn_limit, "token_cap": token_cap,
            "corpus_version": CORPUS_VERSION, "corpus_digest": corpus_digest(generate()),
            "runner_digest": runner_digest(), "lessons_digest": lessons_digest(),
            "prompt_sha256": sha256(template),
            "context_sha256": sha256(ctx_text), "receipt": receipt,
            "started_utc": utcnow(),
        })
        messages = [{"role": "user", "content": prompt}]
        usage_tot: dict[str, int] = {}
        cost, turns, stop = 0.0, 0, "end_turn"
        transcript = run_dir / "transcript.json"
        try:
            while True:
                resp = model.complete(SYSTEM, messages, TOOLS)
                turns += 1
                u = resp.get("usage", {})
                for k, v in u.items():
                    if isinstance(v, int):
                        usage_tot[k] = usage_tot.get(k, 0) + v
                cost += request_cost_usd(model_id, u) if model_id != "fake" else 0.0
                messages.append({"role": "assistant", "content": resp["content"]})
                calls = [b for b in resp["content"] if b.get("type") == "tool_use"]
                if calls:
                    results = []
                    for c in calls:
                        text, err = ws.call(c["name"], c.get("input", {}))
                        results.append({"type": "tool_result", "tool_use_id": c["id"], "content": text, "is_error": err})
                    messages.append({"role": "user", "content": results})
                transcript.write_text(json.dumps({"system": SYSTEM, "messages": messages}, indent=1))
                if billed_tokens(usage_tot) > token_cap:
                    stop = "token_cap"
                    break
                if not calls:
                    stop = "end_turn"
                    break
                if turns >= turn_limit:
                    stop = "turn_limit"
                    break
        except ProviderError as e:
            stop, provider_error, fatal = "provider_error", str(e), e.fatal
        else:
            provider_error, fatal = None, False

    sol = ws.root / "solution.py"
    diagnostic = None
    if stop == "provider_error":
        passed, reason = None, f"provider error (infra, not scored): {provider_error}"
    elif not sol.exists():
        passed, reason = False, "no solution.py"
    else:
        o = evaluate(spec, sol, "prod")
        diagnostic = o.to_json()
        if stop in ("turn_limit", "token_cap"):
            passed, reason = False, f"{stop} (counts as failure; hidden check on the partial solution: {'pass' if o.passed else 'fail'})"
        else:
            passed, reason = o.passed, o.reason

    ledger.close(run_id, {
        "ended_utc": utcnow(), "stop": stop, "turns": turns, "usage": usage_tot,
        "billed_tokens": billed_tokens(usage_tot), "cost_usd": round(cost, 6),
        "passed": passed, "reason": reason, "hidden_check": diagnostic, "fatal": fatal,
    })
    return RunResult(run_id, spec.task_id, arm, stop, passed, reason, turns, billed_tokens(usage_tot),
                     round(cost, 6), fatal)
