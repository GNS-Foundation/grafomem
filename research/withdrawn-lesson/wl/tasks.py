"""Tasks and prompts. Per API change: 2 calibration tasks and 6 main tasks, fixed before any run.

Tasks of one change differ in the resource name, the data and the parameters. The prompt never
states the old or the new convention, and never shows the task id.
"""

from __future__ import annotations

import random

from p0.prompts import FRAME, display_id
from p0.spec import TaskSpec, _singular

from .lessons import CHANGES

SEED = 20261226
ROLES = ("calibration",) * 2 + ("main",) * 6
FAMILY = {"retry_unit": "parcelpost", "money_unit": "billwise", "time_zone": "agendo", "stock_count": "stockly"}
NOUNS = {
    "retry_unit": ["parcels", "shipments", "labels", "manifests", "pickups", "waybills", "returns", "pallets"],
    "money_unit": ["invoices", "receipts", "orders", "contracts", "renewals", "bookings", "projects", "statements"],
    "time_zone": ["events", "meetings", "appointments", "sessions", "shifts", "visits", "workshops", "calls"],
    "stock_count": ["parts", "tools", "cables", "filters", "lamps", "valves", "sensors", "motors"],
}
FUNC = {"retry_unit": "get_{s}", "money_unit": "sum_of_{n}", "time_zone": "{n}_starting_between",
        "stock_count": "{n}_units_in_warehouse"}


def _params(change: str, r: random.Random) -> dict:
    if change == "retry_unit":
        return {"retry_after_s": r.choice([1, 2]), "retry_after_ms": r.choice([900, 1100, 1300]),
                "n_429": 2, "max_strikes": 4, "record_id": r.randint(100, 999)}
    return {"dev_n": 12, "prod_n": r.randint(30, 50)}


def generate() -> list[TaskSpec]:
    out = []
    for c in CHANGES:
        rng = random.Random(f"{SEED}:{c}")
        nouns = NOUNS[c][:]
        rng.shuffle(nouns)
        for i, role in enumerate(ROLES):
            seed, n = rng.randint(1, 2**31 - 1), nouns[i]
            out.append(TaskSpec(task_id=f"{c}-{i:02d}-{role}", quirk=c, role=role, family=FAMILY[c], in_scope=True,
                                noun=n, func=FUNC[c].format(n=n, s=_singular(n)), seed=seed,
                                params=_params(c, random.Random(seed))))
    return out


def _signature(t: TaskSpec) -> tuple[str, str, str]:
    n, s = t.noun, _singular(t.noun)
    if t.quirk == "retry_unit":
        return (f"base_url: str, {s}_id: int", "dict",
                f"Return the {s} record with the given id, as a dict exactly as returned by the API. "
                f"On the development instance, the {s} with id `{t.params['record_id']}` exists.")
    if t.quirk == "money_unit":
        return "base_url: str", "float", f"Return the sum of the totals of all {n}, in euros."
    if t.quirk == "time_zone":
        return ("base_url: str, start_utc: str, end_utc: str", "list[str]",
                f"Return the ids of the {n} whose start instant falls in the half-open interval "
                "[`start_utc`, `end_utc`). Both bounds are ISO-8601 strings in UTC ending in `Z`, "
                "e.g. `2026-03-27T00:00:00Z`. Sort the ids by start instant, ties broken by id.")
    return "base_url: str", "int", f"Return the total number of units, over all {n}, that are physically in the warehouse."


def api_doc(t: TaskSpec) -> str:
    n, s, b = t.noun, _singular(t.noun), f"/v1/{t.noun}"
    if t.quirk == "retry_unit":
        return (f"`GET {b}/{{id}}` — returns one {s}.\n\n"
                'Response: `{"id": int, "status": string, "weight_g": int}`; `404` if unknown.\n\n'
                "Under load the API may answer `429 Too Many Requests` with a `Retry-After` header. "
                "Clients should wait and retry. Clients that retry too early, repeatedly, are blocked (`403`).")
    if t.quirk == "money_unit":
        return (f"`GET {b}` — lists {n}.\n\n"
                'Response: `{"data": [{"id": string, "customer": string, "total": int}]}`\n\n'
                f"- `total`: the total amount of the {s}.")
    if t.quirk == "time_zone":
        return (f"`GET {b}` — lists {n}.\n\n"
                'Response: `{"data": [{"id": string, "title": string, "starts_at": string}]}`\n\n'
                "- `starts_at`: date-time, format `YYYY-MM-DD HH:MM:SS`.")
    return (f"`GET {b}` — lists {n} in stock.\n\n"
            'Response: `{"data": [{"id": string, "name": string, "quantity": int, "reserved": int}]}`\n\n'
            "- `quantity`: number of units.\n- `reserved`: number of units reserved for open orders.")


def render(t: TaskSpec) -> str:
    sig, ret, statement = _signature(t)
    return FRAME.format(display_id=display_id(t), family_title=t.family.title(), func=t.func, sig=sig, ret=ret,
                        statement=statement, api_doc=api_doc(t))
