"""The two kinds of record of SPEC §3 for one arm: a plain log, and the same events signed.

An event is written to the plain log first and then sent to the signer. If the runner stops in
between, `Recorder` sends what is missing when it starts again.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from p0.records import utcnow

from . import ROOT, lessons

RECORDED = ("R-del", "G")
OBSERVER = "withdrawn-lesson-runner"


class Signer:
    """Starts wl.signer_proc and talks to it over HTTP."""

    def __init__(self, folder: Path):
        self.token = secrets.token_hex(16)
        self.proc = subprocess.Popen([sys.executable, "-m", "wl.signer_proc", str(folder)], cwd=ROOT, stdout=subprocess.PIPE,
                                     text=True, env={**{k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"},
                                                     "GRAFOMEM_SIGNER_TOKEN": self.token})
        port = self.proc.stdout.readline().strip()
        if not port:
            raise RuntimeError("the signer process did not start (are the packages of requirements.txt installed?)")
        self.url = f"http://127.0.0.1:{port}/v1/sign/"
        for _ in range(100):
            try:
                self.public_key = self.call("health")["public_key"]
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("the signer process does not answer")

    def call(self, path: str, body: dict | None = None):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as r:
            return json.loads(r.read())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)
        self.proc.stdout.close()


class Recorder:
    def __init__(self, folder: Path, arm: str):
        assert arm in RECORDED
        self.arm, self.path, self.lock = arm, folder / arm / "plain.jsonl", threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.signer = Signer(folder / arm / "signer")
        for e in self.events()[len(self.signer.call("entries")):]:
            self._sign(e)
        if not self.events():
            self._history()

    def events(self) -> list[dict]:
        return [json.loads(x) for x in self.path.read_text().splitlines()] if self.path.exists() else []

    def _history(self):
        """The lessons' life before the first run: issued, then replaced by the correction."""
        pairs = lessons.load()
        for c, p in pairs.items():
            self.add("issued", version=f"old:{c}", text=p.old)
        for c, p in pairs.items():
            self.add("issued", version=f"correction:{c}", text=p.correction)
            self.add("withdrawn", version=f"old:{c}", replaced_by=f"correction:{c}")

    def add(self, kind: str, **data):
        with self.lock:
            e = {"type": kind, "at": utcnow(), "system": self.arm, **data}
            with open(self.path, "a") as f:
                f.write(json.dumps(e, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._sign(e)

    def _sign(self, e: dict):
        subject = f"run:{e['run_id']}" if e["type"] == "supplied" else f"lesson:{e['version']}"
        self.signer.call("observation", {"subject": subject, "state": e["type"], "level": "application",
                                         "evidence": e, "observer": OBSERVER, "observed_at": e["at"]})

    def supplied(self, run_id: str, task_id: str, docs: list[tuple[str, str]]):
        self.add("supplied", run_id=run_id, task_id=task_id, lessons=[{"version": i, "text": x} for i, x in docs])

    def export(self, folder: Path) -> Path:
        """What an outsider gets: the events, the signed entries, the public key and the newest head."""
        d = folder / self.arm
        d.mkdir(parents=True, exist_ok=True)
        entries = self.signer.call("entries")
        for name, rows in (("events.jsonl", self.events()), ("entries.jsonl", entries)):
            (d / name).write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in rows))
        (d / "public_key.txt").write_text(self.signer.public_key + "\n")
        (d / "head.json").write_text(json.dumps({"seq": entries[-1]["seq"], "entry_hash": entries[-1]["entry_hash"]}) + "\n")
        return d

    def stop(self):
        self.signer.stop()
