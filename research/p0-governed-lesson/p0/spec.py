"""Task specifications: quirk families, out-of-scope twins, and the deterministic generator.

Vocabulary (SPEC.md §2):
  formation  — the task a lesson is written from; never scored
  heldout    — same quirk, different surface; scored
  oos        — out-of-scope twin API without the quirk; scored for Q4
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass, field

QUIRKS = ("cursor", "retry_ms", "idempotency", "local_tz", "soft_delete", "partial_batch")

# One in-scope API family per quirk, and one out-of-scope twin family (same domain, no quirk).
FAMILY = {
    "cursor": ("ledgerly", "tallybook"),
    "retry_ms": ("parcelpost", "shipfast"),
    "idempotency": ("orderdesk", "cartwise"),
    "local_tz": ("agendo", "slotly"),
    "soft_delete": ("crmly", "rolodeck"),
    "partial_batch": ("bulkr", "loadline"),
}

# Resource nouns per quirk; held-out tasks draw different nouns from the formation task.
NOUNS = {
    "cursor": ["invoices", "payments", "refunds", "credit_notes", "statements", "receipts", "ledgers", "journals"],
    "retry_ms": ["parcels", "shipments", "labels", "manifests", "pickups", "waybills", "returns", "pallets"],
    "idempotency": ["orders", "bookings", "reservations", "tickets", "subscriptions", "quotes", "requests", "claims"],
    "local_tz": ["events", "meetings", "appointments", "sessions", "shifts", "visits", "classes", "calls"],
    "soft_delete": ["customers", "contacts", "accounts", "leads", "vendors", "members", "partners", "patients"],
    "partial_batch": ["products", "skus", "assets", "devices", "documents", "records", "items", "entries"],
}

ROLES = ("formation",) + ("heldout",) * 5 + ("oos",) * 2


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    quirk: str
    role: str            # formation | heldout | oos
    family: str          # API family name (lesson scope is matched against this)
    in_scope: bool       # False for oos twins (no quirk present)
    noun: str
    func: str            # function the solution must define
    seed: int
    params: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return asdict(self)


def _singular(noun: str) -> str:
    return noun[:-1] if noun.endswith("s") else noun


def _func_name(quirk: str, noun: str) -> str:
    return {
        "cursor": f"list_all_{noun}",
        "retry_ms": f"get_{_singular(noun)}",
        "idempotency": f"create_{_singular(noun)}",
        "local_tz": f"{noun}_starting_between",
        "soft_delete": f"count_active_{noun}",
        "partial_batch": f"upload_{noun}",
    }[quirk]


def _params(quirk: str, rng: random.Random) -> dict:
    if quirk == "cursor":
        return {"page_size": 20, "dev_n": rng.randint(25, 38), "prod_n": rng.randint(120, 160), "page_cap": 3}
    if quirk == "retry_ms":
        return {"retry_after_ms": rng.choice([900, 1100, 1300]), "n_429": 2, "max_strikes": 4, "record_id": rng.randint(100, 999)}
    if quirk == "idempotency":
        return {"payload_ref": f"REF-{rng.randint(10000, 99999)}", "amount": rng.randint(5, 500)}
    if quirk == "local_tz":
        return {"dev_n": 12, "prod_n": 40}
    if quirk == "soft_delete":
        n = rng.randint(30, 50)
        return {"dev_n": rng.randint(8, 14), "prod_n": n, "prod_deleted": rng.randint(5, max(6, n // 4))}
    if quirk == "partial_batch":
        n = rng.randint(12, 24)
        return {"n_items": n, "n_fail": rng.randint(2, max(3, n // 4))}
    raise ValueError(quirk)


def generate(master_seed: int = 20261203) -> list[TaskSpec]:
    """Deterministic: the same master seed always yields the same 48 tasks."""
    out: list[TaskSpec] = []
    for quirk in QUIRKS:
        qrng = random.Random(f"{master_seed}:{quirk}")
        nouns = NOUNS[quirk][:]
        qrng.shuffle(nouns)
        fam_in, fam_oos = FAMILY[quirk]
        for i, role in enumerate(ROLES):
            noun = nouns[i]
            seed = qrng.randint(1, 2**31 - 1)
            in_scope = role != "oos"
            out.append(TaskSpec(
                task_id=f"{quirk}-{i:02d}-{role}",
                quirk=quirk,
                role=role,
                family=fam_in if in_scope else fam_oos,
                in_scope=in_scope,
                noun=noun,
                func=_func_name(quirk, noun),
                seed=seed,
                params=_params(quirk, random.Random(seed)),
            ))
    return out


def corpus_digest(tasks: list[TaskSpec]) -> str:
    blob = json.dumps([t.to_json() for t in tasks], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.blake2b(blob, digest_size=32).hexdigest()


def by_id(tasks: list[TaskSpec]) -> dict[str, TaskSpec]:
    return {t.task_id: t for t in tasks}
