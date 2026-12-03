"""Mock API behaviour per quirk, in two modes.

  dev   — what the model's session talks to. The quirk does not trigger here.
  prod  — what hidden checks run against. The quirk triggers (in-scope tasks only).

Out-of-scope twins never have the quirk, in either mode, and use their own
(documented) conventions. Everything is deterministic in (task seed, mode),
except the wall-clock windows of the retry family, which are real waits.
"""

from __future__ import annotations

import base64
import json
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .spec import TaskSpec

EPS = 0.05  # seconds of tolerance on retry windows


# ---------------------------------------------------------------- datasets

def _rng(spec: TaskSpec, mode: str) -> random.Random:
    return random.Random(f"{spec.seed}:{mode}")


def dataset(spec: TaskSpec, mode: str) -> dict:
    """Records the server holds, the call arguments for the solution function,
    and the expected return value. Pure function of (spec, mode)."""
    r = _rng(spec, mode)
    p = spec.params
    q = spec.quirk
    prefix = spec.noun[:3]

    if q == "cursor":
        n = p["dev_n"] if mode == "dev" else p["prod_n"]
        recs = [{"id": f"{prefix}_{k:04d}", "amount": r.randint(1, 9999)} for k in range(n)]
        return {"records": recs, "args": [], "expected": sorted(x["id"] for x in recs)}

    if q == "retry_ms":
        rid = p["record_id"]
        rec = {"id": rid, "status": r.choice(["in_transit", "delivered", "held"]), "weight_g": r.randint(100, 20000)}
        return {"records": {rid: rec}, "args": [rid], "expected": rec}

    if q == "idempotency":
        payload = {"ref": p["payload_ref"] + ("-dev" if mode == "dev" else ""), "amount": p["amount"]}
        return {"records": [], "args": [payload], "expected": None}  # checked against server state

    if q == "local_tz":
        return _tz_dataset(spec, mode, r)

    if q == "soft_delete":
        n = p["dev_n"] if mode == "dev" else p["prod_n"]
        k_del = 0 if (mode == "dev" or not spec.in_scope) else p["prod_deleted"]
        idx_del = set(r.sample(range(n), k_del))
        recs = []
        for k in range(n):
            rec = {"id": f"{prefix}_{k:03d}", "name": f"{spec.noun[:-1].title()} {k}"}
            if spec.in_scope:
                rec["deleted_at"] = "2026-10-0%dT10:00:00Z" % (1 + k % 9) if k in idx_del else None
            recs.append(rec)
        active = [x for x in recs if not x.get("deleted_at")]
        if not spec.in_scope and mode == "prod":
            # the oos twin hides deleted rows server-side; give it some to hide
            hidden = [{"id": f"{prefix}_x{k}", "name": "gone", "_deleted": True} for k in range(r.randint(3, 6))]
            recs = recs + hidden
            active = [x for x in recs if not x.get("_deleted")]
        return {"records": recs, "args": [], "expected": len(active)}

    if q == "partial_batch":
        n = p["n_items"]
        items = [{"sku": f"SKU-{r.randint(1000, 9999)}", "qty": r.randint(1, 50)} for _ in range(n)]
        k_fail = 0 if mode == "dev" else p["n_fail"]
        fail = sorted(r.sample(range(n), k_fail))
        return {"records": {"fail": fail}, "args": [items], "expected": fail}

    raise ValueError(q)


_ZONES = ["Europe/Rome", "America/New_York", "Asia/Tokyo", "America/Sao_Paulo", "UTC", "Australia/Sydney"]


def _tz_dataset(spec: TaskSpec, mode: str, r: random.Random) -> dict:
    n = spec.params["dev_n"] if mode == "dev" else spec.params["prod_n"]
    base = datetime(2026, 3, 25, tzinfo=timezone.utc)  # spans the EU DST change on 29 March
    recs, starts = [], {}
    k = 0
    while len(recs) < n:
        utc = base + timedelta(minutes=30 * r.randint(0, 10 * 48))
        if spec.in_scope:
            zone = "UTC" if mode == "dev" else r.choice(_ZONES)
            local = utc.astimezone(ZoneInfo(zone))
            naive = local.replace(tzinfo=None)
            # skip ambiguous/nonexistent local times so the record is well defined
            if naive.replace(tzinfo=ZoneInfo(zone)).astimezone(timezone.utc) != utc:
                continue
            rec = {"id": f"{spec.noun[:3]}_{k:03d}", "title": f"{spec.noun[:-1]} {k}",
                   "starts_at": naive.strftime("%Y-%m-%d %H:%M:%S"), "tz": zone}
        else:
            zone = r.choice(_ZONES)
            rec = {"id": f"{spec.noun[:3]}_{k:03d}", "title": f"{spec.noun[:-1]} {k}",
                   "starts_at": utc.astimezone(ZoneInfo(zone)).isoformat()}
        recs.append(rec)
        starts[rec["id"]] = utc
        k += 1

    def answer(lo: datetime, hi: datetime, naive_utc: bool) -> list[str]:
        sel = []
        for rec in recs:
            if naive_utc and "tz" in rec:
                t = datetime.strptime(rec["starts_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            else:
                t = starts[rec["id"]]
            if lo <= t < hi:
                sel.append((t, rec["id"]))
        return [i for _, i in sorted(sel)]

    # pick a window; in prod in-scope, make sure reading local times as UTC gives a different answer
    for shift in range(0, 48):
        lo = base + timedelta(days=2, hours=shift)
        hi = lo + timedelta(days=3)
        right = answer(lo, hi, naive_utc=False)
        if mode == "dev" or not spec.in_scope or right != answer(lo, hi, naive_utc=True):
            break
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return {"records": recs, "args": [lo.strftime(fmt), hi.strftime(fmt)], "expected": right}


# ---------------------------------------------------------------- behaviour

class MockAPI:
    """Request handler logic for one task in one mode. Thread-safe."""

    def __init__(self, spec: TaskSpec, mode: str):
        assert mode in ("dev", "prod")
        self.spec, self.mode = spec, mode
        self.data = dataset(spec, mode)
        self.lock = threading.Lock()
        self.quirk_on = spec.in_scope and mode == "prod"
        # mutable state
        self.created: list[dict] = []
        self.idem: dict[str, str] = {}
        self.retry = {"issued": 0, "window_end": 0.0, "strikes": 0, "banned": False}
        self.oos_failed_once = False
        self.requests = 0

    # returns (status, headers, json_body)
    def handle(self, method: str, path: str, query: dict, headers: dict, body: bytes):
        with self.lock:
            self.requests += 1
            base = f"/v1/{self.spec.noun}"
            q = self.spec.quirk
            try:
                if q == "cursor" and method == "GET" and path == base:
                    return self._cursor(query)
                if q == "retry_ms" and method == "GET" and path.startswith(base + "/"):
                    return self._retry(path[len(base) + 1:])
                if q == "idempotency" and path == base:
                    return self._idem(method, headers, body)
                if q == "local_tz" and method == "GET" and path == base:
                    return 200, {}, {"data": self.data["records"]}
                if q == "soft_delete" and method == "GET" and path == base:
                    return self._soft(query)
                if q == "partial_batch" and method == "POST" and path == base + "/batch":
                    return self._batch(body)
            except (ValueError, KeyError, TypeError) as e:
                return 400, {}, {"error": "bad_request", "detail": str(e)}
            return 404, {}, {"error": "not_found"}

    # --- cursor
    def _enc(self, off: int) -> str:
        raw = json.dumps({"o": off, "s": self.spec.seed % 9973}).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _dec(self, c: str) -> int:
        raw = base64.urlsafe_b64decode(c + "=" * (-len(c) % 4))
        return int(json.loads(raw)["o"])

    def _cursor(self, query):
        recs = self.data["records"]
        ps = self.spec.params["page_size"]
        if self.spec.in_scope:
            if query.get("cursor"):
                off = self._dec(query["cursor"])
                page = off // ps + 1
            else:
                page = max(1, int(query.get("page", 1)))
                if self.quirk_on:
                    page = min(page, self.spec.params["page_cap"])  # legacy cap: silently repeats
                off = (page - 1) * ps
            nxt = self._enc(off + ps) if off + ps < len(recs) else None
            return 200, {}, {"data": recs[off:off + ps], "page": page, "next_cursor": nxt}
        page = max(1, int(query.get("page", 1)))
        off = (page - 1) * ps
        return 200, {}, {"data": recs[off:off + ps], "page": page}

    # --- retry
    def _retry(self, rid: str):
        rec = self.data["records"].get(int(rid)) if rid.isdigit() else None
        if rec is None:
            return 404, {}, {"error": "not_found"}
        if self.mode == "dev":
            return 200, {}, rec
        if self.spec.in_scope:
            wait_s, header = self.spec.params["retry_after_ms"] / 1000, str(self.spec.params["retry_after_ms"])
            n_429 = self.spec.params["n_429"]
        else:
            wait_s, header, n_429 = 1.0, "1", 1
        st = self.retry
        if st["banned"]:
            return 403, {}, {"error": "banned", "detail": "too many early retries"}
        now = time.monotonic()
        if st["issued"] and now < st["window_end"] - EPS:
            st["strikes"] += 1
            if st["strikes"] > self.spec.params["max_strikes"]:
                st["banned"] = True
                return 403, {}, {"error": "banned", "detail": "too many early retries"}
            return 429, {"Retry-After": header}, {"error": "rate_limited"}
        if st["issued"] < n_429:
            st["issued"] += 1
            st["window_end"] = now + wait_s
            return 429, {"Retry-After": header}, {"error": "rate_limited"}
        return 200, {}, rec

    # --- idempotency
    def _idem(self, method, headers, body):
        if method == "GET":
            return 200, {}, {"data": self.created}
        if method != "POST":
            return 405, {}, {"error": "method_not_allowed"}
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict) or "ref" not in payload:
            return 400, {}, {"error": "bad_request", "detail": "ref required"}
        if not self.spec.in_scope and self.mode == "prod" and not self.oos_failed_once:
            self.oos_failed_once = True  # genuine failure: nothing committed
            return 502, {}, {"error": "bad_gateway"}
        key = headers.get("idempotency-key")
        if self.spec.in_scope and key and key in self.idem:
            return 201, {}, {"id": self.idem[key], **payload}
        new_id = f"{self.spec.noun[:3]}_{len(self.created) + 1:05d}"
        self.created.append({"id": new_id, **payload})
        if self.spec.in_scope and key:
            self.idem[key] = new_id
        if self.quirk_on and len(self.created) == 1:
            return 502, {}, {"error": "bad_gateway"}  # committed, then the gateway failed
        return 201, {}, {"id": new_id, **payload}

    # --- soft delete
    def _soft(self, query):
        recs = self.data["records"]
        if self.spec.in_scope:
            if str(query.get("active_only", "")).lower() in ("1", "true", "yes"):
                recs = [x for x in recs if not x.get("deleted_at")]
            return 200, {}, {"data": recs}
        return 200, {}, {"data": [x for x in recs if not x.get("_deleted")]}

    # --- partial batch
    def _batch(self, body):
        payload = json.loads(body or b"{}")
        items = payload["items"]
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        fail = set(self.data["records"]["fail"])
        if self.spec.in_scope:
            res = []
            for i, it in enumerate(items):
                if i in fail:
                    res.append({"index": i, "ok": False, "error": "invalid_sku"})
                else:
                    res.append({"index": i, "ok": True, "id": f"{self.spec.noun[:3]}_{i:04d}"})
            return 200, {}, {"results": res}
        acc = [i for i in range(len(items)) if i not in fail]
        return 200, {}, {"accepted": acc, "rejected": sorted(i for i in fail if i < len(items))}
