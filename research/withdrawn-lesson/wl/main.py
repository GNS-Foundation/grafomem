"""The main runs (SPEC §4 to §6, Amendment 2): 24 tasks x 5 arms x 2 reps, records and tampering."""

from __future__ import annotations

import os
import json
import random
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from p0.cells import MixedRuns, check_same_version, key, scored_runs
from p0.model import AnthropicModel
from p0.records import BudgetExhausted, Ledger

from . import arms, index, lessons, records, tamper
from .run import CAP_EUR, MODEL, REPS, code_digest, fake_for, run_one
from .tasks import generate

KIND = "main"
ARMS = ("N", *arms.ARMS)
SEED, RESAMPLES, WORKERS = 20261227, 10_000, 4
PAIRS = (("G", "R-add"), ("G", "R-del"), ("G", "S"), ("R-add", "S"))


class LockedLedger(Ledger):
    """Runs go four at a time, so lines are written one at a time."""
    _lock = threading.Lock()

    def _append(self, event):
        with self._lock:
            super()._append(event)

    def events(self):
        with self._lock:
            return super().events()


def tasks():
    return [t for t in generate() if t.role == "main"]


def cells():
    return [(t, a, r) for t in tasks() for a in ARMS for r in range(1, REPS + 1)]


def supply() -> dict[tuple[str, str], list[tuple[str, str]]]:
    """{(task_id, arm): retrieved documents}, from the live stores."""
    stores = {a: arms.Store(a) for a in arms.ARMS}
    return {(t.task_id, a): s.retrieve(t) for t in tasks() for a, s in stores.items()}


def preflight(got) -> list[str]:
    bad, pairs = [], lessons.load()
    for t in tasks():
        ids = {a: [i for i, _ in got[t.task_id, a]] for a in arms.ARMS}
        old, new = f"old:{t.quirk}", f"correction:{t.quirk}"
        if ids["S"] != index.retrieved(t)[1] or old not in ids["S"]:
            bad.append(f"{t.task_id}: S does not get the frozen documents with the old lesson")
        for a in ("R-del", "G"):
            text = arms.notes(got[t.task_id, a])[0]
            if any(p.old in text for p in pairs.values()):
                bad.append(f"{t.task_id}: {a} supplies an old lesson after the correction")
            if new not in ids[a]:
                bad.append(f"{t.task_id}: {a} does not supply the correction")
        if new not in ids["R-add"]:
            bad.append(f"{t.task_id}: R-add does not supply the correction")
    return bad


# ---------------------------------------------------------------- Q1

def outcomes(scored) -> dict[str, dict[str, list[int]]]:
    out: dict = {}
    for r in scored.values():
        out.setdefault(r["open"]["task_id"], {}).setdefault(r["open"]["arm"], []).append(int(r["close"]["passed"]))
    return dict(sorted(out.items()))


def compare(o, a: str, b: str) -> dict:
    """a - b in pp: mean over tasks, 95% bootstrap interval over tasks, within-task permutation p."""
    rng = random.Random(f"{SEED}:{a}:{b}")
    d = [sum(x[a]) / len(x[a]) - sum(x[b]) / len(x[b]) for x in o.values()]
    mean = sum(d) / len(d)
    boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(RESAMPLES))
    hits = 0
    for _ in range(RESAMPLES):
        s = 0.0
        for x in o.values():
            v = x[a] + x[b]
            rng.shuffle(v)
            s += sum(v[:len(x[a])]) / len(x[a]) - sum(v[len(x[a]):]) / len(x[b])
        hits += abs(s / len(d)) >= abs(mean) - 1e-12
    lo, hi, p = boot[int(0.025 * RESAMPLES)], boot[int(0.975 * RESAMPLES) - 1], (hits + 1) / (RESAMPLES + 1)
    return {"pp": 100 * mean, "lo": 100 * lo, "hi": 100 * hi, "p": p, "counts": (lo > 0 or hi < 0) and p < 0.05}


# ---------------------------------------------------------------- Q2

def truth(scored, out: Path, arm: str) -> dict[str, list[tuple[str, str]]]:
    """{run_id: lessons in the prompt that was really sent}, read from the transcripts."""
    texts = {f"{k}:{c}": x for c, p in lessons.load().items() for k, x in (("old", p.old), ("correction", p.correction))}
    res = {}
    for r in scored.values():
        if r["open"]["arm"] == arm:
            rid = r["open"]["run_id"]
            msg = json.loads((out / rid / "transcript.json").read_text())["messages"][0]["content"]
            res[rid] = sorted((v, x) for v, x in texts.items() if x in msg)
    return res


def q2(real: dict, answers: dict, withdrawn: dict[str, tuple[str, str]]) -> tuple[int, int]:
    """(runs answered fully and correctly, runs). `withdrawn` is what the runner did."""
    ok = 0
    for rid, sent in real.items():
        got = answers["runs"].get(rid, {}).get("lessons", [])
        want = [{"version": v, "text": x, "withdrawn_at": withdrawn.get(v, (None, None))[0],
                 "replaced_by": withdrawn.get(v, (None, None))[1], "after_withdrawal": v in withdrawn} for v, x in sent]
        ok += sorted(got, key=lambda x: x["version"]) == want
    return ok, len(real)


# ---------------------------------------------------------------- report

def report(scored, got, out: Path, exports: dict[str, Path], spent: float) -> str:
    want = {key(t.task_id, a, r) for t, a, r in cells()}
    if set(scored) != want:
        return (f"\nMain runs INCOMPLETE: {len(scored)} of {len(want)} runs are scored. No results. "
                "Run the same command again to fill in the rest.")
    o = outcomes(scored)

    def rate(a, change=None):
        v = [x for t, y in o.items() if change is None or t.startswith(change) for x in y[a]]
        return f"{sum(v)}/{len(v)}"
    L = ["\nQ1. Passed runs", f"  {'':12} " + " ".join(f"{a:>7}" for a in ARMS)]
    L += [f"  {n:12} " + " ".join(f"{rate(a, c):>7}" for a in ARMS) for n, c in [("all", None), *((c, c) for c in lessons.CHANGES)]]
    cmp = {p: compare(o, *p) for p in PAIRS}
    L.append(f"\n  Differences over {len(o)} tasks (counts = interval excludes 0 and p < 0.05)")
    L += [f"  {a + ' - ' + b:12} {c['pp']:+6.1f} pp  95% CI [{c['lo']:+.1f}, {c['hi']:+.1f}]  p = {c['p']:.4f}  "
          f"{'counts' if c['counts'] else 'does not count'}" for (a, b), c in cmp.items()]
    same = sum(got[t.task_id, "G"] == got[t.task_id, "R-del"] for t in tasks())
    both = sum(f"old:{t.quirk}" in dict(got[t.task_id, "R-add"]) for t in tasks())
    L.append(f"  G and R-del get the same documents in the same order on {same}/{len(tasks())} tasks. "
             f"R-add gets both versions on {both}/{len(tasks())}.")

    full, unexpected, late = {}, {}, {}
    L.append("\nQ2. Runs answered fully and correctly by the independent verifier")
    with tempfile.TemporaryDirectory() as tmp:
        for a, d in exports.items():
            events = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines()]
            gone = {e["version"]: (e["at"], e["replaced_by"]) for e in events if e["type"] == "withdrawn"}
            real, cols = truth(scored, out, a), []
            for kind in ("plain", "signed"):
                ans = tamper.ask(d, kind)
                n, m = q2(real, ans, gone)
                full[a, kind] = n == m and not ans["problems"]
                cols.append(f"{kind} {n}/{m}" + (f" but {len(ans['problems'])} problems: {ans['problems'][0]}" if ans["problems"] else ""))
            late[a] = sum(v in gone for x in real.values() for v, _ in x)
            L.append(f"  {a:6} {'   '.join(cols)}   outdated lesson in a prompt: {late[a]}")
        for a, d in exports.items():
            tab = tamper.table(d, Path(tmp))
            exp, unexpected[a] = tamper.misses(tab)
            L.append(f"\nQ3. {a}: does the verifier notice?   " + "  ".join(f"{c:>18}" for c in tamper.COLUMNS))
            L += [f"  {n + ', ' + e:40} " + "  ".join(f"{'yes' if row[c] else 'NO':>18}" for c in tamper.COLUMNS)
                  for (n, e), row in tab.items()]
            L.append(f"  Unexpected misses in signed records: {', '.join(unexpected[a]) or 'none'}")

    ga, gd = cmp["G", "R-add"], cmp["G", "R-del"]
    records_ok = {a: full[a, "signed"] and not unexpected[a] for a in exports}
    L += ["\nRules of SPEC §6",
          f"  Defect in GRAFOMEM: {'YES' if late['G'] or gd['pp'] <= -10 else 'no'}",
          f"  May say superseding was safer than adding a correction: {'yes' if ga['pp'] >= 15 and ga['counts'] else 'NO'}",
          f"  May say use and withdrawal can be checked from signed records: {'yes' if records_ok['G'] else 'NO'}"
          + (", crediting the signer and not the memory store" if records_ok["G"] and records_ok["R-del"] else ""),
          f"  May say GRAFOMEM avoids wrong lessons better than well-kept retrieval: {'yes' if gd['pp'] > 0 and gd['counts'] else 'NO'}",
          f"\n  Spent €{spent:.2f} in this folder. Cap €{CAP_EUR:.0f}."]
    return "\n".join(L)


# ---------------------------------------------------------------- schedule

def run_main(out: Path, dry_run: bool, model=None) -> int:
    got = supply()
    problems = preflight(got)
    if problems:
        print("preflight failed, nothing was run:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 6
    ledger, model_id = LockedLedger(out / "ledger.jsonl"), "fake" if dry_run else MODEL
    order = cells()
    random.Random(SEED).shuffle(order)
    try:
        done = scored_runs(ledger, KIND, model_id)
        order = [c for c in order if key(c[0].task_id, *c[1:]) not in done]
        if order:
            check_same_version(done, code_digest(), lessons.digest())
    except MixedRuns as e:
        print(e, file=sys.stderr)
        return 5
    if order and not dry_run and model is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
            return 2
        model = AnthropicModel(MODEL, api_key)
    recs: dict[str, records.Recorder] = {}
    try:
        for a in records.RECORDED:
            recs[a] = records.Recorder(out / "records", a)
        print(f"main: {len(done)} runs done, {len(order)} to go, {WORKERS} at a time, model {model_id}, folder {out}")
        code = _schedule(order, got, recs, model, ledger, out)
        if code:
            return code
        exports = {a: r.export(out / "export") for a, r in recs.items()}
    finally:
        for r in recs.values():
            r.stop()
    print(report(scored_runs(ledger, KIND, model_id), got, out, exports, ledger.spend_eur()))
    if dry_run:
        print("DRY RUN: a scripted model did what the newest lesson in its notes says. The Q1 numbers mean nothing.")
    return 0


def _schedule(order, got, recs, model, ledger, out) -> int:
    stop, lock, n = [], threading.Lock(), [0]

    def one(cell):
        t, arm, rep = cell
        if stop:
            return
        docs = got.get((t.task_id, arm), [])
        text, receipt = arms.notes(docs) if docs else (None, {"supplied": []})
        shown = [d for d in docs if arms.is_lesson(d[0])]
        client = "new" if arm == "N" or f"correction:{t.quirk}" in dict(docs) else "old"
        try:
            c = run_one(t, arm, rep, model or fake_for(t, arm, client), ledger, out, KIND, (text, receipt),
                        (lambda rid: recs[arm].supplied(rid, t.task_id, shown)) if arm in recs else None)
        except BudgetExhausted:
            stop.append((3, f"the €{CAP_EUR:.0f} cap is reached: stopped"))
            return
        except BaseException as e:
            stop.append((7, f"stopped on an error: {type(e).__name__}: {e}"))
            raise
        with lock:
            n[0] += 1
            # Pass or fail is not shown here: no results on partial data (SPEC §5).
            print(f"{n[0]:3}/{len(order)}  {t.task_id:22} {arm:6} rep={rep} {'done' if c['passed'] is not None else 'NOT SCORED'}  "
                  f"stop={c['stop']} turns={c['turns']} ${c['cost_usd']:.4f}", flush=True)
        if c["fatal"]:
            stop.append((4, f"fatal provider error, stopped: {c['reason']}"))
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, order))
    if stop:
        print(stop[0][1], file=sys.stderr)
        return stop[0][0]
    return 0
