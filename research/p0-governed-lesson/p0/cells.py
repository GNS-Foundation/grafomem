"""Resumable schedules. A design is a fixed list of (task, arm, rep) cells; each cell gets exactly
one scored run, so repeating a command finishes a schedule and never adds reps."""

from __future__ import annotations


def key(task_id: str, arm: str, rep: int) -> tuple[str, str, int]:
    return task_id, arm, rep


class MixedRuns(RuntimeError):
    pass


def scored_runs(ledger, kind: str, model_id: str) -> dict[tuple, dict]:
    """The first scored run of each cell for this kind and model. Other kinds of run (such as the
    A0 estimate) never count, nor do infra failures or runs without a close record."""
    out: dict[tuple, dict] = {}
    versions = set()
    for r in ledger.runs():
        o, c = r["open"], r["close"]
        if o.get("kind") != kind or o["model"] != model_id:
            continue
        versions.add((o["runner_digest"], o["lessons_digest"]))
        if c is not None and c["passed"] is not None:
            out.setdefault(key(o["task_id"], o["arm"], o["rep"]), r)
    if len(versions) > 1:
        raise MixedRuns("this folder mixes runs made with different code or lessons")
    return out


def check_same_version(scored: dict[tuple, dict], runner_digest: str, lessons_digest: str) -> None:
    """Call before adding runs. A finished schedule can still be reported by later code."""
    for r in scored.values():
        if (r["open"]["runner_digest"], r["open"]["lessons_digest"]) != (runner_digest, lessons_digest):
            raise MixedRuns("this folder holds runs made with different code or lessons; "
                            "one schedule must come from one version")
