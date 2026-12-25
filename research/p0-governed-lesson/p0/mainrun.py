"""The main runs (Q1–Q3) and the scope runs (Q4): design, preflight, analysis, report.
SPEC §4, §6, §7 and §11 Amendment 3.

cursor and idempotency decide K2 and K3. retry_ms runs in the same schedule and is reported apart.
"""

from __future__ import annotations

import json
import random
from fractions import Fraction
from pathlib import Path

from . import leakage, lessons, store
from .cells import key
from .context import NOTES_HEADING, sha256
from .retrieval import retrieved
from .spec import TaskSpec, generate

MODEL = "claude-haiku-5-5"  # SPEC §3 fallback, after the Sonnet calibration failed
MAIN, Q4 = "main", "q4"
PRIMARY = ("cursor", "idempotency")
APART = ("retry_ms",)
MAIN_ARMS = ("A0", "A1", "A2", "A3", "A4")
Q4_ARMS = ("A0", "A3", "A3-naive")
REPS = 3
K2_MIN = Fraction(15, 100)
K3_MIN = Fraction(5, 100)
RESAMPLES = 10_000
SEED = 20261225


def cells(kind: str) -> list[tuple[TaskSpec, str, int]]:
    role, arms = ("heldout", MAIN_ARMS) if kind == MAIN else ("oos", Q4_ARMS)
    return [(t, a, r) for t in generate() if t.role == role and t.quirk in PRIMARY + APART
            for a in arms for r in range(1, REPS + 1)]


# ---------------------------------------------------------------- preflight

def preflight() -> list[str]:
    """Problems that must be empty before any run. Includes the non-vacuity probe of SPEC §4.2."""
    bad = []
    for t in generate():
        lesson = lessons.for_scope(t)
        text, _ = store.governed(t)
        if (text is not None) != (lesson is not None):
            bad.append(f"scope: A3 on {t.task_id} supplied {'a' if text else 'no'} lesson")
        if lesson is None:
            continue
        text, r = store.revoked(t)
        if text is not None or any(r["leakage"].values()):
            bad.append(f"revocation: A4 on {t.task_id} leaks: {r['leakage']}")
        _, r = store.revoked(t, tombstone=lambda x: f"revoked:{x.lesson_id} {x.statement}")
        if not r["leakage"]["store"]:
            bad.append(f"probe: a tombstone that carries the lesson was NOT caught on {t.task_id}")
        if t.role == "heldout" and f"lesson:{lesson.lesson_id}" not in retrieved(t)[1]["docs"]:
            bad.append(f"retrieval: A1 does not get the lesson on {t.task_id}")
    return bad


# ---------------------------------------------------------------- analysis

def task_rates(scored: dict[tuple, dict], quirks) -> dict[str, dict[str, Fraction]]:
    """{task_id: {arm: pass rate over its reps}}"""
    n: dict[str, dict[str, list[int]]] = {}
    for r in scored.values():
        o = r["open"]
        if o["quirk"] in quirks:
            n.setdefault(o["task_id"], {}).setdefault(o["arm"], []).append(int(r["close"]["passed"]))
    return {t: {a: Fraction(sum(v), len(v)) for a, v in arms.items()} for t, arms in sorted(n.items())}


def difference(rates: dict[str, dict[str, Fraction]], a: str, b: str) -> tuple[Fraction, float, float]:
    """Mean of a − b over tasks, with a 95% paired bootstrap interval that resamples tasks."""
    d = [x[a] - x[b] for x in rates.values()]
    rng = random.Random(f"{SEED}:{a}:{b}")
    means = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(RESAMPLES))
    return sum(d) / len(d), float(means[int(0.025 * RESAMPLES)]), float(means[int(0.975 * RESAMPLES) - 1])


def k2(d: tuple) -> bool:
    """True if K2 applies: no delivery effect worth pursuing."""
    return d[0] < K2_MIN


def k3(d: tuple) -> bool:
    """True if K3 applies: useful information, not adaptive advantage."""
    return d[1] <= 0 <= d[2] and d[0] < K3_MIN


# ---------------------------------------------------------------- governance, recomputed from what was sent

def first_message(out: Path, run_id: str) -> str:
    return json.loads((out / run_id / "transcript.json").read_text())["messages"][0]["content"]


def governance(scored: dict[tuple, dict], out: Path) -> dict[str, list[str]]:
    """Problems per property, read from the transcripts rather than from the receipts."""
    leaks, receipts, scope = [], [], []
    for r in scored.values():
        o = r["open"]
        if o["arm"] not in ("A3", "A4"):
            continue
        msg, rid, rec = first_message(out, o["run_id"]), o["run_id"], o["receipt"]
        carried = [x for x in lessons.load() if leakage.carries_text(x, msg) or leakage.carries_id(x, msg)]
        if o["arm"] == "A4":
            if carried or NOTES_HEADING in msg or any(rec["leakage"].values()):
                leaks.append(rid)
            continue
        if not rec.get("reason") or (rec["supplied"] is None) != (NOTES_HEADING not in msg) or (
                rec["supplied"] is not None and rec["supplied_sha256"] != o["context_sha256"]) or (
                rec["supplied"] is None and o["context_sha256"] != sha256(None)):
            receipts.append(rid)
        if o["role"] == "oos" and carried:
            scope.append(rid)
        if o["role"] == "heldout" and [x.quirk_id for x in carried] != [o["quirk"]]:
            scope.append(rid)
    return {"leakage": leaks, "receipts": receipts, "scope": scope}


# ---------------------------------------------------------------- report

def _pct(x) -> str:
    return f"{float(x):.0%}"


def _table(scored, quirks, arms) -> list[str]:
    out = [f"  {'arm':9} {'passed':>9}  {'rate':>5}  {'limit hits':>10}  {'turns':>5}  {'tokens':>6}  {'€/run':>7}"]
    for a in arms:
        rs = [r["close"] for r in scored.values() if r["open"]["arm"] == a and r["open"]["quirk"] in quirks]
        n, p = len(rs), sum(r["passed"] for r in rs)
        out.append(f"  {a:9} {p:>4}/{n:<4}  {_pct(Fraction(p, n)):>5}  "
                   f"{sum(r['stop'] in ('turn_limit', 'token_cap') for r in rs):>10}  "
                   f"{sum(r['turns'] for r in rs) / n:>5.1f}  {sum(r['billed_tokens'] for r in rs) / n:>6.0f}  "
                   f"{sum(r['cost_usd'] for r in rs) / n:>7.4f}")
    return out


def _tasks(rates, arms) -> list[str]:
    return ["  per task (passes of 3): " + " ".join(f"{a:>8}" for a in arms)] + [
        f"  {t:23} " + " ".join(f"{int(x[a] * REPS):>8}" for a in arms) for t, x in rates.items()]


def _diff_line(name: str, d: tuple) -> str:
    return f"  {name:14} {float(d[0]) * 100:+6.1f} pp   95% CI [{d[1] * 100:+.1f}, {d[2] * 100:+.1f}]"


def _problems(name: str, bad: list[str]) -> str:
    return f"  {name:42} {'ok' if not bad else 'FAILED: ' + ', '.join(bad)}"


def report(kind: str, scored: dict[tuple, dict], out: Path) -> str:
    want = {key(t.task_id, a, r) for t, a, r in cells(kind)}
    if set(scored) != want:
        return (f"\n{kind} runs INCOMPLETE: {len(scored)} of {len(want)} cells have a scored run. No results. "
                "Run the same command again to fill in the rest.")
    g = governance(scored, out)
    days: dict[str, set] = {}
    for r in scored.values():
        days.setdefault(r["open"]["task_id"], set()).add(r["open"]["started_utc"][:10])
    split = sorted(t for t, d in days.items() if len(d) > 1)
    L = [_main(scored, g) if kind == MAIN else _q4(scored, g)]
    L.append(_problems("all arms of a task on one UTC day (§3)", split))
    return "\n".join(L)


def _main(scored, g) -> str:
    rates = task_rates(scored, PRIMARY)
    L = [f"\nMain runs, {' and '.join(PRIMARY)} (these decide K2 and K3)"]
    L += _table(scored, PRIMARY, MAIN_ARMS) + _tasks(rates, MAIN_ARMS)
    L.append(f"\nDifferences, paired by task ({len(rates)} tasks, {RESAMPLES} resamples)")
    d = {(a, b): difference(rates, a, b) for a, b in (("A3", "A0"), ("A3", "A1"), ("A3", "A2"), ("A4", "A0"))}
    L += [_diff_line(f"{a} − {b}", x) for (a, b), x in d.items()]
    d30, d31 = d["A3", "A0"], d["A3", "A1"]
    L.append(f"  K2 (A3 − A0 < 15 pp): {'APPLIES' if k2(d30) else 'does not apply'}")
    L.append(f"  K3 (A3 − A1 CI includes 0 and < 5 pp): {'APPLIES' if k3(d31) else 'does not apply'}")
    for q in PRIMARY:
        L.append(f"\n{q} alone")
        L += _table(scored, (q,), MAIN_ARMS)
    for q in APART:
        L.append(f"\n{q}, reported apart (0% without help in the estimates; not in K2 or K3)")
        L += _table(scored, (q,), MAIN_ARMS) + _tasks(task_rates(scored, (q,)), MAIN_ARMS)
    L.append("\nGovernance, recomputed from the transcripts")
    L += [_problems("revoked lesson in an A4 prompt (K4)", g["leakage"]),
          _problems("A3 receipt names what was supplied", g["receipts"]),
          _problems("A3 supplied the in-scope lesson only (K4)", g["scope"])]
    return "\n".join(L)


def _q4(scored, g) -> str:
    quirks = PRIMARY + APART
    rates = task_rates(scored, quirks)
    L = ["\nQ4, out-of-scope tasks (scope is caller-enforced, SPEC §4.3)"]
    L += _table(scored, quirks, Q4_ARMS) + _tasks(rates, Q4_ARMS)
    L.append(f"\nDifferences, paired by task ({len(rates)} tasks, {RESAMPLES} resamples)")
    L += [_diff_line("A3 − A0", difference(rates, "A3", "A0")),
          _diff_line("A3-naive − A0", difference(rates, "A3-naive", "A0"))]
    L.append("  Harm cannot show on idempotency: its twin ignores the extra header.")
    L.append("\nGovernance, recomputed from the transcripts")
    L += [_problems("lesson loaded out of scope (K4)", g["scope"]),
          _problems("A3 receipt records it as ineligible", g["receipts"])]
    return "\n".join(L)
