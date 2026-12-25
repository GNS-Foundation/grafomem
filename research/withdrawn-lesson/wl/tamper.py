"""Q3: alter copies of the exported records and ask the independent verifier (SPEC §4, Amendment 2).

Two editors, neither with the signing key. The *simple* one makes the edit and stops. The *careful*
one also recomputes everything that needs no key.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import ROOT

VERIFIER = ROOT / "verifier" / "verify.py"
WIRE = "%Y-%m-%dT%H:%M:%S.%fZ"


def _dump(x) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _rows(p: Path) -> list:
    return [json.loads(x) for x in p.read_text().splitlines()]


def _write(p: Path, rows: list):
    p.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in rows))


def _uses(events) -> list[int]:
    return [i for i, e in enumerate(events) if e["type"] == "supplied"]


def _time(ev, en, careful):
    i = next(i for i, e in enumerate(ev) if e["type"] == "withdrawn")
    # to just after the event before it, so that the order of times still looks right
    ev[i]["at"] = (datetime.strptime(ev[i - 1]["at"], WIRE) + timedelta(microseconds=1)).strftime(WIRE)


def _text(ev, en, careful):
    e = ev[_uses(ev)[0]]
    x = e["lessons"][0]
    x["text"] += " Always."
    if careful:  # and wherever the same version appears, so that the log agrees with itself
        for o in ev:
            for y in o.get("lessons", []):
                if y["version"] == x["version"]:
                    y["text"] = x["text"]
            if o["type"] == "issued" and o["version"] == x["version"]:
                o["text"] = x["text"]


def _remove(ev, en, careful):
    i = _uses(ev)[len(_uses(ev)) // 2]
    del ev[i], en[i]


def _swap(ev, en, careful):
    i = _uses(ev)[0]
    if careful:
        ev[i]["at"], ev[i + 1]["at"] = ev[i + 1]["at"], ev[i]["at"]
    ev[i], ev[i + 1] = ev[i + 1], ev[i]
    en[i], en[i + 1] = en[i + 1], en[i]


def _last(ev, en, careful):
    del ev[-1], en[-1]


EDITS = {"withdrawal time changed": _time, "lesson text changed": _text, "use after withdrawal removed": _remove,
         "two entries swapped": _swap, "last entry removed": _last}


def edit(src: Path, dst: Path, name: str, careful: bool):
    shutil.copytree(src, dst)
    ev, en = _rows(src / "events.jsonl"), _rows(src / "entries.jsonl")
    EDITS[name](ev, en, careful)
    if careful:
        link = "0" * 64
        for i, (e, s) in enumerate(zip(ev, en)):
            s["receipt"]["before"] = "evidence-sha256:" + _sha(_dump(e))
            s.update(seq=i, prev_entry_hash=link, entry_hash=_sha(link + _dump(s["receipt"])))
            link = s["entry_hash"]
    _write(dst / "events.jsonl", ev)
    _write(dst / "entries.jsonl", en)


def ask(folder: Path, kind: str, head: Path | None = None) -> dict:
    """The verifier runs as its own process and gets only a folder."""
    p = subprocess.run([sys.executable, "-I", str(VERIFIER), str(folder), kind, *(["--head", str(head)] if head else [])],
                       capture_output=True, text=True, timeout=120)
    if p.returncode not in (0, 1) or not p.stdout:
        raise RuntimeError(f"the verifier failed: {p.stderr[-500:]}")
    return json.loads(p.stdout)


COLUMNS = ("plain", "signed", "signed + kept head")


def table(export: Path, scratch: Path) -> dict[tuple[str, str], dict[str, bool]]:
    """{(edit, editor): {column: noticed}}"""
    out = {}
    for name in EDITS:
        for editor in ("simple", "careful"):
            d = scratch / f"{export.name}-{name}-{editor}".replace(" ", "_")
            edit(export, d, name, editor == "careful")
            res = (ask(d, "plain"), ask(d, "signed"), ask(d, "signed", export / "head.json"))
            out[name, editor] = {c: bool(x["problems"]) for c, x in zip(COLUMNS, res)}
    return out


def misses(tab) -> tuple[list[str], list[str]]:
    """(expected, unexpected) misses in signed records. Only a removed last entry without a kept head is expected."""
    exp, unexp = [], []
    for (name, editor), row in tab.items():
        for c in COLUMNS[1:]:
            if not row[c]:
                (exp if name == "last entry removed" and c == "signed" else unexp).append(f"{name}, {editor} editor, {c}")
    return exp, unexp
