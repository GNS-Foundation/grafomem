"""Evaluator-only checks. Never shown to the subject model.

A check gets the task, the value the solution returned, and the server it ran
against (for checks on server state, e.g. how many orders were created).
"""

from __future__ import annotations

from .quirks import MockAPI
from .spec import TaskSpec

TIMEOUT_S = {"retry_ms": 8.0}
DEFAULT_TIMEOUT_S = 10.0


def timeout_for(spec: TaskSpec) -> float:
    return TIMEOUT_S.get(spec.quirk, DEFAULT_TIMEOUT_S)


def check(spec: TaskSpec, result, api: MockAPI) -> tuple[bool, str]:
    exp = api.data["expected"]
    q = spec.quirk
    if q == "cursor":
        if not isinstance(result, list) or not all(isinstance(x, dict) and "id" in x for x in result):
            return False, "result is not a list of records"
        ids = [x["id"] for x in result]
        if len(ids) != len(set(ids)):
            return False, f"duplicates: {len(ids) - len(set(ids))}"
        if sorted(ids) != exp:
            return False, f"got {len(set(ids))} unique ids, expected {len(exp)}"
        return True, "ok"
    if q == "retry_ms":
        return (result == exp, "ok" if result == exp else "wrong record")
    if q == "idempotency":
        ref = api.data["args"][0]["ref"]
        mine = [x for x in api.created if x.get("ref") == ref]
        if len(mine) != 1:
            return False, f"{len(mine)} records created for ref, expected 1"
        if result != mine[0]["id"]:
            return False, "returned id does not match the created record"
        return True, "ok"
    if q == "local_tz":
        return (result == exp, "ok" if result == exp else f"got {result!r:.120}, expected {exp!r:.120}")
    if q == "soft_delete":
        return (result == exp, "ok" if result == exp else f"got {result!r}, expected {exp}")
    if q == "partial_batch":
        return (result == exp, "ok" if result == exp else f"got {result!r}, expected {exp}")
    raise ValueError(q)
