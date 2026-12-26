"""`python3 -m lc` checks the lab and prints the table in RESULTS.md. It is free and needs only the standard library."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from . import scripted
from .history import MAIN, build
from .office import VERSIONS, Office
from .reconcile import reconcile
from .score import score

FROZEN = Path(__file__).resolve().parent.parent / "histories.sha256"


def digest_histories() -> str:
    """Every record, deletion and answer of every history."""
    h = hashlib.sha256()
    for spec in MAIN:
        x = build(*spec)
        h.update(repr([(a.how, a.key, a.right and a.right.value) for a in x.affected]).encode())
        for v in VERSIONS:
            db = Office(x, v).db
            for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                h.update(repr((t, db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall())).encode())
    return h.hexdigest()


def pooled(repair, version: str) -> dict[str, int]:
    total: dict[str, int] = {}
    for spec in MAIN:
        o = Office(build(*spec), version)
        repair(o)
        for k, n in score(o).row().items():
            total[k] = total.get(k, 0) + n
    return total


def main() -> int:
    same = FROZEN.read_text().split()[0] == digest_histories()
    print("histories match histories.sha256" if same else "HISTORIES DIFFER from histories.sha256")
    for name, repair in (("does nothing", scripted.nothing), ("holds the answer key", scripted.answer_key), ("plain reconciliation", reconcile)):
        print(f"\n{name}")
        for v in VERSIONS:
            t = pooled(repair, v)
            print(f"  {v:9} {t['affected']} affected: {t['put_right']} put right, {t['named_gap']} named as missing, {t['hidden']} not noticed; "
                  f"{t['wrongly_touched']} of {t['unaffected']} others wrongly changed; {t['lost_everywhere']} counted apart")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
