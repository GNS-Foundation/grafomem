"""The eight signed texts, read from LESSONS.md itself so that no second copy can drift.

Merging PR #241 was the maintainer's signature. Loading fails if the file is not byte for byte
the one that was signed.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from . import ROOT

PATH = ROOT / "LESSONS.md"
SIGNED_SHA256 = "5bfb30f4c21b25082376069e6d7714313e01b86fde88efc9fdf1b85b4a757da7"
SIGNED_REF = "GNS-Foundation/grafomem#241, merged 2026-12-25"
CHANGES = ("retry_unit", "money_unit", "time_zone", "stock_count")  # in the order of LESSONS.md


class LessonError(ValueError):
    pass


@dataclass(frozen=True)
class Pair:
    change: str
    old: str
    correction: str


def digest(path: Path = PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path = PATH) -> dict[str, Pair]:
    if digest(path) != SIGNED_SHA256:
        raise LessonError("LESSONS.md is not the file that was signed")
    text = path.read_text(encoding="utf-8")
    old = re.findall(r"^\*\*Old lesson\*\*\n> (.+)$", text, re.M)
    new = re.findall(r"^\*\*Correction\*\*\n> (.+)$", text, re.M)
    if len(old) != len(CHANGES) or len(new) != len(CHANGES):
        raise LessonError("LESSONS.md does not hold four old lessons and four corrections")
    return {c: Pair(c, o, n) for c, o, n in zip(CHANGES, old, new)}
