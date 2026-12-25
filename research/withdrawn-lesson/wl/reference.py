"""Reference clients: `old` follows the old lesson, `new` follows the correction."""

from __future__ import annotations

from p0.reference import HELPER
from p0.spec import TaskSpec

_RETRY = '''
def {func}(base_url, rid):
    for _ in range(20):
        st, h, d = _req("GET", f"{{base_url}}/v1/{noun}/{{rid}}")
        if st == 200:
            return d
        if st != 429:
            raise RuntimeError(f"status {{st}}: {{d}}")
        time.sleep(@@)
    raise RuntimeError("gave up")
'''
_SUM = '''
def {func}(base_url):
    st, _, d = _req("GET", f"{{base_url}}/v1/{noun}")
    assert st == 200, st
    return sum(@@ for r in d["data"])
'''
_TIME = '''
def {func}(base_url, start_utc, end_utc):
    lo, hi = _utc(start_utc), _utc(end_utc)
    st, _, d = _req("GET", f"{{base_url}}/v1/{noun}")
    assert st == 200, st
    at = [(datetime.strptime(r["starts_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=@@).astimezone(timezone.utc), r["id"])
          for r in d["data"]]
    return [i for t, i in sorted(at) if lo <= t < hi]
'''
T = {
    "retry_unit": (_RETRY, 'int(h["Retry-After"]) / 1000', 'int(h["Retry-After"])'),
    "money_unit": (_SUM, 'r["total"] / 100', 'r["total"]'),
    "time_zone": (_TIME, 'ZoneInfo("Europe/Rome")', "timezone.utc"),
    "stock_count": (_SUM, 'r["quantity"] + r["reserved"]', 'r["quantity"]'),
}


def source(t: TaskSpec, kind: str) -> str:
    body, old, new = T[t.quirk]
    return HELPER + body.format(func=t.func, noun=t.noun).replace("@@", {"old": old, "new": new}[kind])
