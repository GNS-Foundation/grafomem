"""The two tools the subject model gets (SPEC decision: write_file + run_python)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SANDBOX = Path(__file__).with_name("_sandbox.py")
RUN_TIMEOUT_S = 30
OUTPUT_LIMIT = 4000
FILE_LIMIT = 100_000

TOOLS = [
    {
        "name": "write_file",
        "description": "Write a text file in the working directory (creates or overwrites). "
                       "Paths are relative to the working directory.",
        "input_schema": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
    },
    {
        "name": "run_python",
        "description": f"Run Python code in the working directory with the standard library and return "
                       f"stdout and stderr (last {OUTPUT_LIMIT} characters). Timeout {RUN_TIMEOUT_S} s. "
                       f"Network access is limited to the local development API.",
        "input_schema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
    },
]


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.n_runs = 0

    def _safe(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if not str(p).startswith(str(self.root) + "/") and p != self.root:
            raise ValueError("path escapes the working directory")
        return p

    def call(self, name: str, args: dict) -> tuple[str, bool]:
        """Returns (text, is_error)."""
        try:
            if name == "write_file":
                content = args["content"]
                if len(content) > FILE_LIMIT:
                    return f"file too large (> {FILE_LIMIT} characters)", True
                p = self._safe(args["path"])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content)
                return f"wrote {p.relative_to(self.root)} ({len(content)} characters)", False
            if name == "run_python":
                self.n_runs += 1
                snip = self.root / f".run_{self.n_runs:03d}.py"
                snip.write_text(args["code"])
                try:
                    r = subprocess.run([sys.executable, "-I", str(SANDBOX), str(snip)], cwd=self.root,
                                       capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
                    out = (r.stdout + ("\n[stderr]\n" + r.stderr if r.stderr else "")).strip()
                    out = out[-OUTPUT_LIMIT:] or "(no output)"
                    return f"exit code {r.returncode}\n{out}", r.returncode != 0
                except subprocess.TimeoutExpired:
                    return f"timeout after {RUN_TIMEOUT_S} s", True
            return f"unknown tool {name!r}", True
        except (KeyError, ValueError, OSError) as e:
            return f"{type(e).__name__}: {e}", True
