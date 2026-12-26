"""Independent recomputation of the results. Shares no code with wl/, p0/ or GRAFOMEM.

  python results/recompute.py [TRANSCRIPTS]     (needs `cryptography` for the signed records)

Reads ledger.jsonl and export/. The checks on what the agent was really sent also need the
transcripts, by default results/transcripts.jsonl. Uses its own parsing, statistics and seed."""

import hashlib
import itertools
import json
import pathlib
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict

HERE = pathlib.Path(__file__).parent
ARMS = ["N", "S", "R-add", "R-del", "G"]


def lines(name):
    return [json.loads(x) for x in (HERE / name).read_text().splitlines()]


opened = {e["run_id"]: e for e in lines("ledger.jsonl") if e["event"] == "open"}
closed = {e["run_id"]: e for e in lines("ledger.jsonl") if e["event"] == "close"}
path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "transcripts.jsonl"
prompt = {}
if path.exists():
    prompt = {t["run_id"]: t["messages"][0]["content"] for t in map(json.loads, path.read_text().splitlines())}
    assert prompt.keys() == opened.keys()
assert opened.keys() == closed.keys() and len(opened) == 288
assert all(c["passed"] == c["hidden_check"]["passed"] and c["stop"] == "end_turn" for c in closed.values())
assert {o["model"] for o in opened.values()} == {"claude-haiku-5-5"}

md = (HERE.parent / "LESSONS.md").read_text()
quotes = re.findall(r"^> (.+)$", md, re.M)
old, new = quotes[0::2], quotes[1::2]
assert len(old) == len(new) == 4

cells = defaultdict(list)
for r, o in opened.items():
    cells[o["kind"], o["task_id"], o["arm"]].append((o["rep"], r))
assert all(sorted(x for x, _ in v) == [1, 2] for v in cells.values()) and len(cells) == 144

print("Passed runs")
for kind in ("calibrate", "main"):
    n = defaultdict(Counter)
    for r, o in opened.items():
        if o["kind"] == kind:
            for q in ("all", o["quirk"]):
                n[q][o["arm"]] += closed[r]["passed"]
                n[q][o["arm"], "n"] += 1
    for q in sorted(n):
        print(f"  {kind:9} {q:12}", "  ".join(f"{a} {n[q][a]}/{n[q][a, 'n']}" for a in [*ARMS, "correct"] if n[q][a, "n"]))

rng = random.Random(7)
tasks = sorted({t for k, t, _ in cells if k == "main"})
score = {(t, a): [closed[r]["passed"] for _, r in cells["main", t, a]] for t in tasks for a in ARMS}
print("Differences (own bootstrap over tasks; exact within-task permutation by convolution)")
for a, b in (("G", "R-add"), ("G", "R-del"), ("G", "S"), ("R-add", "S")):
    d = [sum(score[t, a]) - sum(score[t, b]) for t in tasks]      # in half-tasks
    boot = sorted(sum(rng.choice(d) for _ in d) for _ in range(20_000))
    dist = {0: 1.0}
    for t in tasks:
        v = score[t, a] + score[t, b]
        step = Counter(sum(v[i] for i in c) * 2 - sum(v) for c in itertools.combinations(range(4), 2))
        nxt = defaultdict(float)
        for s, p in dist.items():
            for x, k in step.items():
                nxt[s + x] += p * k / 6
        dist = nxt
    p = sum(q for s, q in dist.items() if abs(s) >= abs(sum(d)))
    pp = 100 / (2 * len(tasks))
    print(f"  {a} - {b}: {sum(d) * pp:+.1f} pp [{boot[500] * pp:+.1f}, {boot[19_499] * pp:+.1f}], exact p = {p:.2g}")

if prompt:
    print("What the prompts held (main runs)")
    for a in ARMS:
        rs = [r for r, o in opened.items() if o["kind"] == "main" and o["arm"] == a]
        print(f"  {a:6} an old lesson in {sum(any(x in prompt[r] for x in old) for r in rs)}/{len(rs)}, "
              f"a correction in {sum(any(x in prompt[r] for x in new) for r in rs)}/{len(rs)}")
    bare = {r: re.sub(r"127\.0\.0\.1:\d+", "HOST", p) for r, p in prompt.items()}
    print("  G and R-del prompts identical apart from the port:",
          sum({bare[r] for _, r in cells["main", t, "G"]} == {bare[r] for _, r in cells["main", t, "R-del"]} for t in tasks), "of", len(tasks))
else:
    print("No transcripts: the checks on the prompts are skipped")

print("Records")
for a in ("R-del", "G"):
    d = HERE / "export" / a
    out = json.loads(subprocess.run([sys.executable, str(HERE.parent / "verifier" / "verify.py"), str(d), "signed", "--head",
                                     str(d / "head.json")], capture_output=True, text=True).stdout)
    rs = {r for r, o in opened.items() if o["kind"] == "main" and o["arm"] == a}
    ok = "not checked" if not prompt else sum({x["text"] for x in out["runs"][r]["lessons"]} == {x for x in old + new if x in prompt[r]}
             and not any(x["after_withdrawal"] for x in out["runs"][r]["lessons"]) for r in rs)
    link, chained = "0" * 64, True
    for e in lines(f"export/{a}/entries.jsonl"):
        chained &= f"log_prev={link};log_seq={e['seq']};" in e["receipt"]["basis"]
        link = hashlib.sha256((link + json.dumps(e["receipt"], sort_keys=True, separators=(",", ":"))).encode()).hexdigest()
        chained &= link == e["entry_hash"]
    print(f"  {a:6} verifier problems: {len(out['problems'])}; runs in the records = runs made: {out['runs'].keys() == rs}; "
          f"lessons match the prompt: {ok} of {len(rs)}; every entry signs its place: {chained}")
print(f"Cost: ${sum(c['cost_usd'] for c in closed.values()):.2f}")
