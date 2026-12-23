"""The calibration gate (SPEC §5, §11 Amendment 2): schedule, rule and report.

The two quirks are constants, not options: nobody can rerun calibration on another pair
until one passes. The A0 rate the gate uses is pooled over both quirks. The per-quirk
reading is always reported next to it and never decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .pricing import CHECKPOINT_EUR, USD_TO_EUR
from .spec import TaskSpec, generate

KIND = "calibrate"
QUIRKS = ("cursor", "idempotency")
ARMS = ("A0", "oracle")
REPS = 3
A0_MIN, A0_MAX = Fraction(10, 100), Fraction(60, 100)  # both ends included
MIN_GAIN = Fraction(30, 100)
REMAINING_RUNS = 450 + 72  # SPEC §6: main + Q4


def cells() -> list[tuple[TaskSpec, str, int]]:
    return [(t, arm, rep) for t in generate() if t.role == "heldout" and t.quirk in QUIRKS
            for arm in ARMS for rep in range(1, REPS + 1)]


def key(task_id: str, arm: str, rep: int) -> tuple[str, str, int]:
    return task_id, arm, rep


class MixedCalibration(RuntimeError):
    pass


def scored_runs(ledger, model_id: str, runner_digest: str, lessons_digest: str) -> dict[tuple, dict]:
    """The first scored run of each calibration cell for this model. Other kinds of run (such as
    the A0 estimate) never count, nor do infra failures or runs without a close record."""
    out: dict[tuple, dict] = {}
    for r in ledger.runs():
        o, c = r["open"], r["close"]
        if o.get("kind") != KIND or o["model"] != model_id:
            continue
        if (o["runner_digest"], o["lessons_digest"]) != (runner_digest, lessons_digest):
            raise MixedCalibration("this folder holds calibration runs made with different code or lessons; "
                                   "one calibration must come from one version")
        if c is not None and c["passed"] is not None:
            out.setdefault(key(o["task_id"], o["arm"], o["rep"]), r)
    return out


@dataclass(frozen=True)
class Rates:
    a0_pass: int
    a0_n: int
    oracle_pass: int
    oracle_n: int

    @property
    def a0(self) -> Fraction:
        return Fraction(self.a0_pass, self.a0_n)

    @property
    def oracle(self) -> Fraction:
        return Fraction(self.oracle_pass, self.oracle_n)

    @property
    def in_band(self) -> bool:
        return A0_MIN <= self.a0 <= A0_MAX

    @property
    def gains(self) -> bool:
        return self.oracle - self.a0 >= MIN_GAIN

    @property
    def ok(self) -> bool:
        return self.in_band and self.gains


def rates(scored: dict[tuple, dict], quirk: str | None = None) -> Rates:
    n = {a: [0, 0] for a in ARMS}
    for r in scored.values():
        if quirk is None or r["open"]["quirk"] == quirk:
            n[r["open"]["arm"]][0] += bool(r["close"]["passed"])
            n[r["open"]["arm"]][1] += 1
    return Rates(*n["A0"], *n["oracle"])


def verdict(scored: dict[tuple, dict]) -> str:
    """PASS or FAIL on the pooled rates; INCOMPLETE until every cell has a scored run."""
    if set(scored) != {key(t.task_id, a, r) for t, a, r in cells()}:
        return "INCOMPLETE"
    return "PASS" if rates(scored).ok else "FAIL"


def projected_total_eur(scored: dict[tuple, dict], spent_eur: float) -> float:
    """Spend so far plus the remaining runs, each at the mean cost of the dearer arm."""
    means = []
    for a in ARMS:
        costs = [r["close"]["cost_usd"] for r in scored.values() if r["open"]["arm"] == a]
        means.append(sum(costs) / len(costs) if costs else 0.0)
    return spent_eur + REMAINING_RUNS * max(means) * USD_TO_EUR


def _line(name: str, r: Rates) -> str:
    return (f"  {name:12} A0 {r.a0_pass:2}/{r.a0_n:<2} = {float(r.a0):4.0%}   "
            f"oracle {r.oracle_pass:2}/{r.oracle_n:<2} = {float(r.oracle):4.0%}   "
            f"gain {float(r.oracle - r.a0) * 100:+.0f} pp   "
            f"A0 in 10–60%: {'yes' if r.in_band else 'NO'}   gain ≥ 30 pp: {'yes' if r.gains else 'NO'}")


def report(scored: dict[tuple, dict], spent_eur: float) -> str:
    v, total = verdict(scored), len(cells())
    if v == "INCOMPLETE":
        return (f"\nCalibration INCOMPLETE: {len(scored)} of {total} cells have a scored run. "
                "No verdict. Run the same command again to fill in the rest.")
    per = {q: rates(scored, q) for q in QUIRKS}
    out = ["\nCalibration gate (SPEC §5, pooled over both quirks: Amendment 2)", _line("pooled", rates(scored)),
           f"  GATE: {v}", "\nPer quirk (always reported, does not decide):"]
    out += [_line(q, r) for q, r in per.items()]
    if v == "PASS" and not all(r.ok for r in per.values()):
        out.append("  NOTE: the pooled gate passes, but not every quirk passes on its own. Report both.")
    out.append("\nMean billed tokens per run (input / cached input / output):")
    for a in ARMS:
        us = [r["close"]["usage"] for r in scored.values() if r["open"]["arm"] == a]

        def mean(*ks):
            return sum(u.get(k, 0) or 0 for u in us for k in ks) / len(us)
        out.append(f"  {a:12} {mean('input_tokens'):.0f} / "
                   f"{mean('cache_read_input_tokens', 'cache_creation_input_tokens'):.0f} / {mean('output_tokens'):.0f}")
    p = projected_total_eur(scored, spent_eur)
    out.append(f"Projected pilot cost: €{p:.2f} (this folder's spend + {REMAINING_RUNS} runs at the dearer arm's mean)")
    if p > CHECKPOINT_EUR:
        out.append(f"COST CHECKPOINT: projection is over €{CHECKPOINT_EUR:.0f}. Stop for a maintainer decision (SPEC §5).")
    return "\n".join(out)
