"""Run records (SPEC §8): an append-only ledger with an `open` event written before the model
session and a `close` event written after. A run without a close event is *not observed*,
never a zero. Spend counts closed runs at their recorded cost and unclosed runs at the
worst case for their token cap (K5 must not be undercounted).
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .pricing import CAP_EUR, USD_TO_EUR, worst_case_run_usd

P0_DIR = Path(__file__).resolve().parent


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def runner_digest() -> str:
    """Hash of every p0/*.py and the frozen A1 retrieval, so a record names exactly what produced it."""
    h = hashlib.blake2b(digest_size=16)
    for p in [*sorted(P0_DIR.glob("*.py")), P0_DIR.parent / "retrieval" / "a1.json"]:
        h.update(p.name.encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


class BudgetExhausted(RuntimeError):
    pass


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _append(self, event: dict) -> None:
        line = json.dumps(event, sort_keys=True) + "\n"
        with open(self.path, "a") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def open(self, record: dict) -> None:
        self._append({"event": "open", "at": utcnow(), **record})

    def close(self, run_id: str, data: dict) -> None:
        self._append({"event": "close", "at": utcnow(), "run_id": run_id, **data})

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()]

    def runs(self) -> list[dict]:
        out: dict[str, dict] = {}
        for e in self.events():
            if e["event"] == "open":
                out[e["run_id"]] = {"open": e, "close": None}
            elif e["event"] == "close" and e["run_id"] in out:
                out[e["run_id"]]["close"] = e
        return list(out.values())

    def spend_eur(self) -> float:
        usd = 0.0
        for r in self.runs():
            if r["close"] is not None:
                usd += r["close"]["cost_usd"]
            else:
                usd += worst_case_run_usd(r["open"]["model"], r["open"]["token_cap"]) if r["open"]["model"] != "fake" else 0.0
        return usd * USD_TO_EUR

    def check_budget(self, cap_eur: float = CAP_EUR) -> None:
        s = self.spend_eur()
        if s >= cap_eur:
            raise BudgetExhausted(f"K5: spend €{s:.2f} has reached the €{cap_eur:.0f} cap")
