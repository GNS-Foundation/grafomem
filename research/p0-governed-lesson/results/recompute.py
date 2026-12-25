"""Independent recomputation of the P0 results from the ledgers (SPEC §9.5).

Shares no code with p0/: standard library only, its own parsing, statistics and seed.
Run from research/p0-governed-lesson:  python results/recompute.py"""

import json
import pathlib
import random
import re
from collections import defaultdict

LEDGERS = pathlib.Path(__file__).parent / "ledgers"
TRANSCRIPTS = pathlib.Path(__file__).parent / "transcripts"


def load(name):
    """[(open, close)] for every run; fails on a run without a close or on a cell scored twice."""
    opened, closed = {}, {}
    for line in (LEDGERS / f"{name}.jsonl").read_text().splitlines():
        e = json.loads(line)
        (opened if e["event"] == "open" else closed)[e["run_id"]] = e
    assert opened.keys() == closed.keys(), "a run has no close record"
    cells = {(o["task_id"], o["arm"], o["rep"]) for o in opened.values()}
    assert len(cells) == len(opened), "a cell was run twice"
    assert len({(o["runner_digest"], o["lessons_digest"], o["model"]) for o in opened.values()}) == 1
    assert all(c["passed"] == c["hidden_check"]["passed"] for c in closed.values())
    return [(opened[r], closed[r]) for r in opened]


def by_task(runs, quirks):
    """{task: {arm: [0/1, 0/1, 0/1]}}"""
    out = defaultdict(lambda: defaultdict(list))
    for o, c in runs:
        if o["quirk"] in quirks:
            out[o["task_id"]][o["arm"]].append(int(c["passed"]))
    return out


def compare(tasks, a, b, rng, n=10_000):
    """Mean difference in pp, 95% bootstrap interval over tasks, and a within-task permutation p-value."""
    d = [sum(t[a]) / len(t[a]) - sum(t[b]) / len(t[b]) for t in tasks.values()]
    boot = sorted(sum(rng.choices(d, k=len(d))) / len(d) for _ in range(n))
    extreme = 0
    for _ in range(n):
        s = 0.0
        for t in tasks.values():
            x = t[a] + t[b]
            rng.shuffle(x)
            s += sum(x[:len(t[a])]) / len(t[a]) - sum(x[len(t[a]):]) / len(t[b])
        extreme += abs(s) >= abs(sum(d)) - 1e-9
    return 100 * sum(d) / len(d), 100 * boot[int(.025 * n)], 100 * boot[int(.975 * n) - 1], (extreme + 1) / (n + 1)


def show(name, groups, pairs, rng):
    runs = load(name)
    print(f"\n{name}: {len(runs)} runs, €{sum(c['cost_usd'] for _, c in runs):.4f}")
    for quirks in groups:
        tasks = by_task(runs, quirks)
        print("  " + " + ".join(quirks))
        for arm in sorted({o["arm"] for o, _ in runs}):
            sel = [c for o, c in runs if o["arm"] == arm and o["quirk"] in quirks]
            print(f"    {arm:9} {sum(c['passed'] for c in sel):>3}/{len(sel):<3} "
                  f"tokens {sum(c['billed_tokens'] for c in sel) / len(sel):>6.0f}  "
                  f"cost {sum(c['cost_usd'] for c in sel) / len(sel):.5f}")
        for a, b in pairs:
            m, lo, hi, p = compare(tasks, a, b, rng)
            print(f"    {a} - {b}: {m:+.1f} pp [{lo:+.1f}, {hi:+.1f}], permutation p = {p:.4f}")


def same_prompts(name, arm):
    """Tasks on which every prompt of `arm` equals every A0 prompt, with the mock API's port masked."""
    cell = {o["run_id"]: (o["task_id"], o["arm"]) for o, _ in load(name)}
    lines = (TRANSCRIPTS / f"{name}.jsonl").read_text().splitlines()
    prompts = defaultdict(set)
    for r in map(json.loads, lines):
        prompts[cell.pop(r["run_id"])].add(re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:PORT", r["messages"][0]["content"]))
    assert not cell, "a run has no transcript"
    tasks = {t for t, _ in prompts}
    same = sum(len(prompts[t, arm] | prompts[t, "A0"]) == 1 for t in tasks)
    print(f"{name}: the {arm} prompt equals the A0 prompt on {same} of {len(tasks)} tasks")


if __name__ == "__main__":
    rng = random.Random(1)
    primary = ("cursor", "idempotency")
    show("calibrate-sonnet", [primary, ("cursor",), ("idempotency",)], [("oracle", "A0")], rng)
    show("calibrate-haiku", [primary, ("cursor",), ("idempotency",)], [("oracle", "A0")], rng)
    show("main-haiku", [primary, ("cursor",), ("idempotency",), ("retry_ms",)],
         [("A3", "A0"), ("A3", "A1"), ("A3", "A2"), ("A2", "A0"), ("A4", "A0")], rng)
    show("q4-haiku", [("cursor",), ("idempotency",), ("retry_ms",)], [("A3", "A0"), ("A3-naive", "A0")], rng)
    print()
    same_prompts("main-haiku", "A4")
    same_prompts("q4-haiku", "A3")
