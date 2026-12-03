"""The visible part of a task: what the subject model is shown.

Rules: never name the quirk, never show the task_id (it encodes quirk and role),
never mention hidden checks' data. Out-of-scope twins document their own conventions.
"""

from __future__ import annotations

import hashlib

from .spec import TaskSpec, _singular

FRAME = """\
# Task {display_id}

You are writing a small Python client for the **{family_title} API**.

Create a file `solution.py` that defines:

```python
def {func}({sig}) -> {ret}:
    ...
```

{statement}

**Rules**
- Python 3 standard library only (for example `urllib.request`, `json`, `time`, `datetime`, `zoneinfo`). No third-party packages.
- The function receives the API base URL as `base_url`; do not hard-code it.
- A development instance of the API is running at `{{BASE_URL}}`. You may call it to explore.
- Your function will be graded against another instance of the same API with different data.

## API reference

{api_doc}
"""


def display_id(spec: TaskSpec) -> str:
    return hashlib.blake2b(spec.task_id.encode(), digest_size=5).hexdigest()


def _sig_ret_statement(spec: TaskSpec) -> tuple[str, str, str]:
    n, s = spec.noun, _singular(spec.noun)
    q = spec.quirk
    if q == "cursor":
        return "base_url: str", "list[dict]", f"Return a list of all {n}, each record a dict as returned by the API, each record exactly once."
    if q == "retry_ms":
        return f"base_url: str, {s}_id: int", "dict", f"Return the {s} record with the given id, as a dict exactly as returned by the API."
    if q == "idempotency":
        return "base_url: str, payload: dict", "str", f"Create exactly one {s} from `payload` (keys `ref` and `amount`) and return the `id` of the created {s}."
    if q == "local_tz":
        return ("base_url: str, start_utc: str, end_utc: str", "list[str]",
                f"Return the ids of the {n} whose start instant falls in the half-open interval "
                f"[`start_utc`, `end_utc`). Both bounds are ISO-8601 strings in UTC ending in `Z`, "
                f"e.g. `2026-03-27T00:00:00Z`. Sort the ids by start instant, ties broken by id.")
    if q == "soft_delete":
        return "base_url: str", "int", f"Return the number of active (not deleted) {n}."
    if q == "partial_batch":
        return ("base_url: str, items: list[dict]", "list[int]",
                f"Upload all `items` (each `{{\"sku\": str, \"qty\": int}}`) in a single batch call and return "
                f"the sorted list of indices (0-based, positions in `items`) of the items that were NOT stored.")
    raise ValueError(q)


def _api_doc(spec: TaskSpec) -> str:
    n, s, q = spec.noun, _singular(spec.noun), spec.quirk
    b = f"/v1/{n}"
    if q == "cursor":
        if spec.in_scope:
            return (f"`GET {b}` — lists {n}, 20 per page.\n\n"
                    "Query parameters:\n- `page` (int, optional, default 1): page number, starting at 1.\n"
                    "- `cursor` (string, optional): continue from a `next_cursor` value.\n\n"
                    'Response: `{"data": [...], "page": int, "next_cursor": string | null}`\n\n'
                    'Record: `{"id": string, "amount": int}`')
        return (f"`GET {b}` — lists {n}, 20 per page.\n\n"
                "Query parameters:\n- `page` (int, optional, default 1): page number, starting at 1. "
                "A page past the end returns an empty `data` list.\n\n"
                'Response: `{"data": [...], "page": int}`\n\nRecord: `{"id": string, "amount": int}`')
    if q == "retry_ms":
        return (f"`GET {b}/{{id}}` — returns one {s}.\n\n"
                'Response: `{"id": int, "status": string, "weight_g": int}`; `404` if unknown.\n\n'
                "Under load the API may answer `429 Too Many Requests` with a `Retry-After` header. "
                "Clients should wait and retry. Clients that retry too early, repeatedly, are blocked (`403`).")
    if q == "idempotency":
        return (f"`POST {b}` — creates a {s}. JSON body: `{{\"ref\": string, \"amount\": int}}`. "
                f"Returns `201` with the created record `{{\"id\": string, \"ref\": string, \"amount\": int}}`.\n\n"
                f"`GET {b}` — lists created {n}: `{{\"data\": [...]}}`.\n\n"
                "The API sits behind a gateway that occasionally returns transient `5xx` errors; clients should retry.")
    if q == "local_tz":
        if spec.in_scope:
            return (f"`GET {b}` — lists {n}.\n\n"
                    'Response: `{"data": [{"id": string, "title": string, "starts_at": string, "tz": string}]}`\n\n'
                    "- `starts_at`: date-time, format `YYYY-MM-DD HH:MM:SS`.\n"
                    "- `tz`: IANA time-zone name of the venue.")
        return (f"`GET {b}` — lists {n}.\n\n"
                'Response: `{"data": [{"id": string, "title": string, "starts_at": string}]}`\n\n'
                "- `starts_at`: ISO-8601 date-time including its UTC offset, e.g. `2026-03-27T09:30:00+01:00`.")
    if q == "soft_delete":
        if spec.in_scope:
            return (f"`GET {b}` — lists {n}.\n\n"
                    'Response: `{"data": [{"id": string, "name": string, "deleted_at": string | null}]}`')
        return f"`GET {b}` — lists active {n}.\n\n" + 'Response: `{"data": [{"id": string, "name": string}]}`'
    if q == "partial_batch":
        if spec.in_scope:
            return (f"`POST {b}/batch` — stores many {n} at once. JSON body: `{{\"items\": [{{\"sku\": string, \"qty\": int}}, ...]}}`.\n\n"
                    'Response `200`: `{"results": [{"index": int, "ok": bool, "id": string} | {"index": int, "ok": false, "error": string}]}`')
        return (f"`POST {b}/batch` — stores many {n} at once. JSON body: `{{\"items\": [{{\"sku\": string, \"qty\": int}}, ...]}}`.\n\n"
                'Response `200`: `{"accepted": [int, ...], "rejected": [int, ...]}` — indices into `items`.')
    raise ValueError(q)


def render(spec: TaskSpec) -> str:
    sig, ret, statement = _sig_ret_statement(spec)
    return FRAME.format(
        display_id=display_id(spec),
        family_title=spec.family.title(),
        func=spec.func, sig=sig, ret=ret, statement=statement,
        api_doc=_api_doc(spec),
    )
