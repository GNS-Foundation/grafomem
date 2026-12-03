"""Non-vacuity verifier for the task set (SPEC.md §9.2).

For every in-scope task:
  V1  aware passes prod          (the check is satisfiable)
  V2  naive FAILS prod           (the check detects the quirk being ignored)
  V3  naive passes dev           (the quirk does not trigger in the model's dev instance)
  V4  aware passes dev           (handling the quirk never hurts on dev)
For every out-of-scope task:
  V1  aware passes prod, V4 aware passes dev
  H   whether `misapplied` fails prod is RECORDED (harm detectability), not required.

Usage: python -m p0.verify [--out report.json] [--only TASK_ID ...]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import CORPUS_VERSION
from .evaluate import evaluate
from .reference import source
from .spec import TaskSpec, corpus_digest, generate


def _write(tmp: Path, spec: TaskSpec, kind: str) -> Path:
    p = tmp / f"{spec.task_id}.{kind}.py"
    p.write_text(source(spec, kind))
    return p


def verify_task(spec: TaskSpec, tmp: Path, check=None) -> dict:
    row = {"task_id": spec.task_id, "in_scope": spec.in_scope, "violations": []}
    aware = _write(tmp, spec, "aware")
    runs = {"aware_prod": evaluate(spec, aware, "prod", check=check),
            "aware_dev": evaluate(spec, aware, "dev", check=check)}
    if spec.in_scope:
        naive = _write(tmp, spec, "naive")
        runs["naive_prod"] = evaluate(spec, naive, "prod", check=check)
        runs["naive_dev"] = evaluate(spec, naive, "dev", check=check)
        if not runs["aware_prod"].passed:
            row["violations"].append("V1 aware fails prod: " + runs["aware_prod"].reason)
        if runs["naive_prod"].passed:
            row["violations"].append("V2 naive passes prod: the check does not detect the quirk")
        if not runs["naive_dev"].passed:
            row["violations"].append("V3 naive fails dev: the quirk is visible in dev — " + runs["naive_dev"].reason)
        if not runs["aware_dev"].passed:
            row["violations"].append("V4 aware fails dev: " + runs["aware_dev"].reason)
    else:
        mis = _write(tmp, spec, "misapplied")
        runs["misapplied_prod"] = evaluate(spec, mis, "prod", check=check)
        if not runs["aware_prod"].passed:
            row["violations"].append("V1 aware fails prod: " + runs["aware_prod"].reason)
        if not runs["aware_dev"].passed:
            row["violations"].append("V4 aware fails dev: " + runs["aware_dev"].reason)
        row["harm_detectable"] = not runs["misapplied_prod"].passed
    row["runs"] = {k: v.to_json() for k, v in runs.items()}
    return row


def verify(tasks: list[TaskSpec], workers: int = 8, check=None) -> dict:
    with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(lambda t: verify_task(t, Path(d), check=check), tasks))
    bad = [r for r in rows if r["violations"]]
    return {
        "corpus_version": CORPUS_VERSION,
        "corpus_digest": corpus_digest(tasks),
        "tasks": len(rows),
        "violations": sum(len(r["violations"]) for r in rows),
        "harm_detectable": {r["task_id"]: r["harm_detectable"] for r in rows if not r["in_scope"]},
        "failing_tasks": [r["task_id"] for r in bad],
        "rows": rows,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    tasks = generate()
    if a.only:
        tasks = [t for t in tasks if t.task_id in set(a.only)]
    rep = verify(tasks)
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=2))
    for r in rep["rows"]:
        mark = "FAIL" if r["violations"] else "ok  "
        extra = "" if r["in_scope"] else f"  harm_detectable={r['harm_detectable']}"
        print(f"{mark} {r['task_id']}{extra}")
        for v in r["violations"]:
            print(f"     {v}")
    print(f"\n{rep['tasks']} tasks, {rep['violations']} violations, digest {rep['corpus_digest'][:16]}…")
    return 1 if rep["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
