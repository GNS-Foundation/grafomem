"""Run a solution against a mock instance and apply the hidden check.

The solution runs in a separate `python -I` process with a hard timeout; the mock
server and the check run in this process, so the solution never sees the check.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import hidden
from ._call import MARK
from .mockapi import MockServer
from .spec import TaskSpec

CALL = Path(__file__).with_name("_call.py")


@dataclass
class Outcome:
    task_id: str
    mode: str
    passed: bool
    reason: str
    elapsed_s: float
    requests: int

    def to_json(self) -> dict:
        return asdict(self)


def evaluate(spec: TaskSpec, solution: Path, mode: str = "prod", timeout: float | None = None,
             check=None) -> Outcome:
    check = check or hidden.check
    timeout = timeout if timeout is not None else hidden.timeout_for(spec)
    with MockServer(spec, mode) as srv:
        args = json.dumps(srv.api.data["args"])
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(CALL), str(solution), spec.func, srv.base_url, args],
                capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return Outcome(spec.task_id, mode, False, f"timeout after {timeout:.0f}s", time.monotonic() - t0, srv.api.requests)
        elapsed = time.monotonic() - t0
        line = next((x for x in proc.stdout.splitlines()[::-1] if x.startswith(MARK)), None)
        if line is None:
            return Outcome(spec.task_id, mode, False, f"no result (exit {proc.returncode}): {proc.stderr[-300:]}", elapsed, srv.api.requests)
        res = json.loads(line[len(MARK):])
        if not res["ok"]:
            return Outcome(spec.task_id, mode, False, f"exception: {res['error']}", elapsed, srv.api.requests)
        ok, why = check(spec, res["value"], srv.api)
        return Outcome(spec.task_id, mode, ok, why, elapsed, srv.api.requests)
