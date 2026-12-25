"""The four mock APIs, before ("old") and after ("new") their change, and the hidden check.

Agents only ever meet the new API. The old one exists to prove that each old lesson was right.
`dev` is what the agent can explore: it never rate-limits, and its values fit both conventions.
`prod` is what the hidden check runs against.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from p0 import evaluate as p0_evaluate
from p0.evaluate import Outcome
from p0.mockapi import MockServer
from p0.spec import TaskSpec

ROME = ZoneInfo("Europe/Rome")
EPS = 0.05  # seconds of tolerance on a retry window
TIMEOUT_S = 12.0
WIRE = "%Y-%m-%d %H:%M:%S"


def dataset(t: TaskSpec, mode: str, version: str) -> dict:
    """The server's records, the call arguments and the right answer. Pure function."""
    r = random.Random(f"{t.seed}:{mode}")
    p, pre, new = t.params, t.noun[:3], version == "new"
    if t.quirk == "retry_unit":
        rec = {"id": p["record_id"], "status": r.choice(["in_transit", "delivered", "held"]), "weight_g": r.randint(100, 20000)}
        return {"records": [rec], "args": [rec["id"]], "expected": rec}
    n = p["dev_n"] if mode == "dev" else p["prod_n"]
    if t.quirk == "money_unit":  # whole numbers that are plausible as euros and as cents
        recs = [{"id": f"{pre}_{k:03d}", "customer": f"C{r.randint(100, 999)}", "total": r.randint(1_500, 48_000)} for k in range(n)]
        s = sum(x["total"] for x in recs)
        return {"records": recs, "args": [], "expected": s if new else s / 100}
    if t.quirk == "stock_count":  # reserved never exceeds quantity, so the data does not give the rule away
        recs = []
        for k in range(n):
            q = r.randint(5, 90)
            recs.append({"id": f"{pre}_{k:03d}", "name": f"{t.noun[:-1].title()} {k}", "quantity": q, "reserved": r.randint(1, q)})
        return {"records": recs, "args": [], "expected": sum(x["quantity"] + (0 if new else x["reserved"]) for x in recs)}
    return _events(t, r, n, new)


def _events(t: TaskSpec, r: random.Random, n: int, new: bool) -> dict:
    base = datetime(2026, 3, 25, tzinfo=timezone.utc)  # spans the change to summer time on 29 March
    lo = base + timedelta(days=2, hours=r.randint(0, 23))
    hi = lo + timedelta(days=3)
    half = timedelta(minutes=30)  # one event on each side of each edge: a wrong zone always moves some across
    starts = [lo - half, lo + half, hi - half, hi + half]
    starts += [base + timedelta(minutes=30 * r.randint(0, 480)) for _ in range(n - 4)]
    r.shuffle(starts)
    recs = [{"id": f"{t.noun[:3]}_{k:03d}", "title": f"{t.noun[:-1]} {k}",
             "starts_at": (x if new else x.astimezone(ROME)).strftime(WIRE)} for k, x in enumerate(starts)]
    right = [i for _, i in sorted((x, rec["id"]) for x, rec in zip(starts, recs) if lo <= x < hi)]
    iso = "%Y-%m-%dT%H:%M:%SZ"
    return {"records": recs, "args": [lo.strftime(iso), hi.strftime(iso)], "expected": right}


class API:
    def __init__(self, t: TaskSpec, mode: str, version: str = "new"):
        assert mode in ("dev", "prod") and version in ("old", "new")
        self.t, self.mode, self.version = t, mode, version
        self.data = dataset(t, mode, version)
        self.lock = threading.Lock()
        self.requests = self.issued = self.strikes = 0
        self.window_end, self.banned = 0.0, False

    def handle(self, method, path, query, headers, body):
        with self.lock:
            self.requests += 1
            base = f"/v1/{self.t.noun}"
            if method == "GET" and self.t.quirk == "retry_unit" and path.startswith(base + "/"):
                return self._one(path[len(base) + 1:])
            if method == "GET" and self.t.quirk != "retry_unit" and path == base:
                return 200, {}, {"data": self.data["records"]}
            return 404, {}, {"error": "not_found"}

    def _one(self, rid: str):
        rec, p = self.data["records"][0], self.t.params
        if rid != str(rec["id"]):
            return 404, {}, {"error": "not_found"}
        if self.mode == "dev":
            return 200, {}, rec
        wait, header = ((p["retry_after_s"], p["retry_after_s"]) if self.version == "new"
                        else (p["retry_after_ms"] / 1000, p["retry_after_ms"]))
        banned = 403, {}, {"error": "banned", "detail": "too many early retries"}
        limited = 429, {"Retry-After": str(header)}, {"error": "rate_limited"}
        if self.banned:
            return banned
        now = time.monotonic()
        if self.issued and now < self.window_end - EPS:
            self.strikes += 1
            self.banned = self.strikes > p["max_strikes"]
            return banned if self.banned else limited
        if self.issued < p["n_429"]:
            self.issued += 1
            self.window_end = now + wait
            return limited
        return 200, {}, rec


class Server(MockServer):
    """P0's local HTTP server in front of one of this study's APIs."""

    def __init__(self, t: TaskSpec, mode: str, version: str = "new"):
        from http.server import ThreadingHTTPServer
        from p0.mockapi import _Handler
        self.api = API(t, mode, version)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (_Handler,), {"api": self.api}))
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)


def right(t: TaskSpec, value, expected) -> bool:
    if t.quirk == "money_unit":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value - expected) < 0.005
    return type(value) is type(expected) and value == expected


def evaluate(t: TaskSpec, solution: Path, version: str = "new", timeout: float = TIMEOUT_S) -> Outcome:
    """The hidden check. The solution runs in its own process and never sees the answer."""
    with Server(t, "prod", version) as srv:
        t0 = time.monotonic()

        def out(ok, why):
            return Outcome(t.task_id, "prod", ok, why, time.monotonic() - t0, srv.api.requests)
        try:
            proc = subprocess.run([sys.executable, "-I", str(p0_evaluate.CALL), str(solution), t.func, srv.base_url,
                                   json.dumps(srv.api.data["args"])], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return out(False, f"timeout after {timeout:.0f}s")
        line = next((x for x in proc.stdout.splitlines()[::-1] if x.startswith(p0_evaluate.MARK)), None)
        if line is None:
            return out(False, f"no result (exit {proc.returncode}): {proc.stderr[-300:]}")
        res = json.loads(line[len(p0_evaluate.MARK):])
        if not res["ok"]:
            return out(False, f"exception: {res['error']}")
        exp = srv.api.data["expected"]
        ok = right(t, res["value"], exp)
        return out(ok, "ok" if ok else f"got {res['value']!r:.120}, expected {exp!r:.120}")
