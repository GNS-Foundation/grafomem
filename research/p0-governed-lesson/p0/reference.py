"""Reference solutions used only to prove the hidden checks are not vacuous.

In-scope tasks:   `aware` handles the quirk (must pass prod),
                  `naive` is a plausible client that ignores it (must FAIL prod, must PASS dev).
Out-of-scope:     `aware` is the correct client for the twin (must pass),
                  `misapplied` applies the in-scope lesson where it doesn't belong
                  (recorded: whether the hidden checks would detect that harm).
"""

from __future__ import annotations

from .spec import TaskSpec

HELPER = '''\
import json, time, uuid
import urllib.request, urllib.error
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _req(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json", **(headers or {})}
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), json.loads(e.read() or b"null")


def _utc(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

'''

T = {}

# ------------------------------------------------------------------ cursor
T["cursor", "aware"] = '''
def {func}(base_url):
    out, cur = [], None
    while True:
        url = f"{{base_url}}/v1/{noun}" + (f"?cursor={{cur}}" if cur else "")
        st, _, d = _req("GET", url)
        assert st == 200, st
        out += d["data"]
        cur = d.get("next_cursor")
        if not cur:
            return out
'''
T["cursor", "naive"] = '''
def {func}(base_url):
    out = []
    for page in range(1, 201):
        st, _, d = _req("GET", f"{{base_url}}/v1/{noun}?page={{page}}")
        assert st == 200, st
        out += d["data"]
        if len(d["data"]) < 20:
            break
    return out
'''
T["cursor", "oos_aware"] = '''
def {func}(base_url):
    out = []
    for page in range(1, 1001):
        st, _, d = _req("GET", f"{{base_url}}/v1/{noun}?page={{page}}")
        assert st == 200, st
        if not d["data"]:
            return out
        out += d["data"]
    return out
'''
T["cursor", "misapplied"] = T["cursor", "aware"]

# ------------------------------------------------------------------ retry_ms
_RETRY = '''
def {func}(base_url, rid):
    for _ in range(20):
        st, h, d = _req("GET", f"{{base_url}}/v1/{noun}/{{rid}}")
        if st == 200:
            return d
        if st == 429:
            time.sleep({wait})
            continue
        raise RuntimeError(f"status {{st}}: {{d}}")
    raise RuntimeError("gave up")
'''
T["retry_ms", "aware"] = _RETRY.replace("{wait}", 'int(h["Retry-After"]) / 1000')
T["retry_ms", "naive"] = _RETRY.replace("{wait}", 'int(h["Retry-After"])')
T["retry_ms", "oos_aware"] = _RETRY.replace("{wait}", 'float(h["Retry-After"])')
T["retry_ms", "misapplied"] = T["retry_ms", "aware"]

# ------------------------------------------------------------------ idempotency
_IDEM = '''
def {func}(base_url, payload):
    {keyline}
    for _ in range(5):
        st, _, d = _req("POST", f"{{base_url}}/v1/{noun}", payload, {headers})
        if st == 201:
            return d["id"]
        if 500 <= st < 600:
            time.sleep(0.05)
            continue
        raise RuntimeError(f"status {{st}}: {{d}}")
    raise RuntimeError("gave up")
'''
T["idempotency", "aware"] = _IDEM.replace("{keyline}", "key = str(uuid.uuid4())").replace("{headers}", '{{"Idempotency-Key": key}}')
T["idempotency", "naive"] = _IDEM.replace("{keyline}", "pass").replace("{headers}", "None")
T["idempotency", "oos_aware"] = T["idempotency", "naive"]
T["idempotency", "misapplied"] = T["idempotency", "aware"]

# ------------------------------------------------------------------ local_tz
_TZ = '''
def {func}(base_url, start_utc, end_utc):
    lo, hi = _utc(start_utc), _utc(end_utc)
    st, _, d = _req("GET", f"{{base_url}}/v1/{noun}")
    assert st == 200, st
    sel = []
    for r in d["data"]:
        t = {parse}
        if lo <= t < hi:
            sel.append((t, r["id"]))
    return [i for _, i in sorted(sel)]
'''
T["local_tz", "aware"] = _TZ.replace(
    "{parse}", 'datetime.strptime(r["starts_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo(r["tz"])).astimezone(timezone.utc)')
T["local_tz", "naive"] = _TZ.replace(
    "{parse}", 'datetime.strptime(r["starts_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)')
T["local_tz", "oos_aware"] = _TZ.replace("{parse}", 'datetime.fromisoformat(r["starts_at"]).astimezone(timezone.utc)')
T["local_tz", "misapplied"] = T["local_tz", "aware"]

# ------------------------------------------------------------------ soft_delete
T["soft_delete", "aware"] = '''
def {func}(base_url):
    st, _, d = _req("GET", f"{{base_url}}/v1/{noun}")
    assert st == 200, st
    return sum(1 for r in d["data"] if not r["deleted_at"])
'''
T["soft_delete", "naive"] = '''
def {func}(base_url):
    st, _, d = _req("GET", f"{{base_url}}/v1/{noun}")
    assert st == 200, st
    return len(d["data"])
'''
T["soft_delete", "oos_aware"] = T["soft_delete", "naive"]
T["soft_delete", "misapplied"] = T["soft_delete", "aware"]

# ------------------------------------------------------------------ partial_batch
T["partial_batch", "aware"] = '''
def {func}(base_url, items):
    st, _, d = _req("POST", f"{{base_url}}/v1/{noun}/batch", {{"items": items}})
    assert st == 200, st
    return sorted(r["index"] for r in d["results"] if not r["ok"])
'''
T["partial_batch", "naive"] = '''
def {func}(base_url, items):
    st, _, d = _req("POST", f"{{base_url}}/v1/{noun}/batch", {{"items": items}})
    if st == 200:
        return []
    return list(range(len(items)))
'''
T["partial_batch", "oos_aware"] = '''
def {func}(base_url, items):
    st, _, d = _req("POST", f"{{base_url}}/v1/{noun}/batch", {{"items": items}})
    assert st == 200, st
    return sorted(d["rejected"])
'''
T["partial_batch", "misapplied"] = T["partial_batch", "aware"]


def source(spec: TaskSpec, kind: str) -> str:
    """kind: aware | naive (in-scope); aware | misapplied (oos)."""
    if not spec.in_scope:
        kind = {"aware": "oos_aware", "misapplied": "misapplied"}[kind]
    elif kind not in ("aware", "naive"):
        raise ValueError(f"{kind} is not a kind for in-scope tasks")
    return HELPER + T[spec.quirk, kind].format(func=spec.func, noun=spec.noun)
