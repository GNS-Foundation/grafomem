"""Independent verifier (SPEC §4, Q2). Shares no code with the runner or with GRAFOMEM.

  python verify.py FOLDER plain
  python verify.py FOLDER signed [--head FILE]

FOLDER holds events.jsonl and, for signed records, entries.jsonl and public_key.txt. --head is a
copy of the newest link that the verifier got earlier by another way. Needs `cryptography` for
signed records and nothing else outside the standard library.

Prints {"problems": [...], "runs": {run_id: {"lessons": [{version, text, withdrawn_at, replaced_by,
after_withdrawal}]}}}. The answers can be trusted only if `problems` is empty.
"""

import hashlib
import json
import pathlib
import sys


def rows(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def compact(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def check_signed(events, entries, public_key_hex, head=None):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    key, bad, link = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex)), [], "0" * 64
    if len(events) != len(entries):
        bad.append(f"{len(events)} events but {len(entries)} signed entries")
    for i, e in enumerate(entries):
        r = e["receipt"]
        signed = "|".join(["grafomem-receipt-v2", r["before"], r["after"], r["scope"], r["key_id"], r["timestamp"], r.get("basis", "")])
        try:
            key.verify(bytes.fromhex(r["signature"]), signed.encode())
        except InvalidSignature:
            bad.append(f"entry {i}: signature")
        if e["prev_entry_hash"] != link or e["entry_hash"] != sha(link + compact(r)):
            bad.append(f"entry {i}: link")
        basis = dict(p.split("=", 1) for p in r.get("basis", "").split(";") if "=" in p)
        if basis.get("log_seq") != str(i) or basis.get("log_prev") != link:
            bad.append(f"entry {i}: place")
        if i < len(events) and r["before"] != "evidence-sha256:" + sha(compact(events[i])):
            bad.append(f"entry {i}: event does not match")
        link = e["entry_hash"]
    if head and not (head["seq"] < len(entries) and entries[head["seq"]]["entry_hash"] == head["entry_hash"]):
        bad.append("newest known entry is missing")
    return bad


def answer(events):
    """(problems, runs) from the events alone."""
    bad, text, gone, runs = [], {}, {}, {}
    if [e["at"] for e in events] != sorted(e["at"] for e in events):
        bad.append("events are not in time order")
    for e in events:
        if e["type"] == "issued":
            text[e["version"]] = e["text"]
        elif e["type"] == "withdrawn":
            gone[e["version"]] = (e["at"], e["replaced_by"])
    for e in events:
        if e["type"] != "supplied":
            continue
        got = []
        for x in e["lessons"]:
            v, (at, by) = x["version"], gone.get(x["version"], (None, None))
            if text.get(v) != x["text"]:
                bad.append(f"run {e['run_id']}: text differs from the issued {v}")
            got.append({"version": v, "text": x["text"], "withdrawn_at": at, "replaced_by": by,
                        "after_withdrawal": at is not None and e["at"] >= at})
        runs[e["run_id"]] = {"lessons": got}
    return bad, runs


def verify(folder, kind, head=None):
    folder = pathlib.Path(folder)
    events = rows(folder / "events.jsonl")
    bad, runs = answer(events)
    if kind == "signed":
        bad += check_signed(events, rows(folder / "entries.jsonl"), (folder / "public_key.txt").read_text().strip(), head)
    return {"problems": bad, "runs": runs}


if __name__ == "__main__":
    a = sys.argv[1:]
    held = json.loads(pathlib.Path(a[a.index("--head") + 1]).read_text()) if "--head" in a else None
    out = verify(a[0], a[1], held)
    print(json.dumps(out, indent=1))
    sys.exit(1 if out["problems"] else 0)
