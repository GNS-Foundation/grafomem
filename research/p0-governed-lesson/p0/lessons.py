"""Signed lessons and shams (SPEC §4.1, lessons/lessons.json).

Loading fails unless every entry is signed off and its text is the text that was signed:
`signed_off.text_sha256` covers the statement and the sham, so an edit needs a new sign-off.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .spec import FAMILY, TaskSpec

LESSONS_PATH = Path(__file__).resolve().parent.parent / "lessons" / "lessons.json"
MAX_WORDS = 80  # SPEC §4.1


class LessonError(ValueError):
    pass


@dataclass(frozen=True)
class Lesson:
    lesson_id: str
    quirk_id: str
    scope: str                      # API family, matched against TaskSpec.family
    statement: str
    sham: str
    key_terms: tuple[str, ...]      # what the lesson tells you; the sham must contain none of them
    evidence_ref: tuple[str, ...]   # run ids of the formation failures it was written from
    signed_by: str
    signed_date: str


def text_sha256(statement: str, sham: str) -> str:
    return hashlib.sha256((statement + "\0" + sham).encode()).hexdigest()


def load(path: Path | None = None) -> list[Lesson]:
    out = []
    for e in json.loads(Path(path or LESSONS_PATH).read_text(encoding="utf-8"))["lessons"]:
        lid, sign = e["lesson_id"], e.get("signed_off") or {}
        if not sign.get("by") or not sign.get("date"):
            raise LessonError(f"{lid}: not signed off")
        if sign.get("text_sha256") != text_sha256(e["statement"], e["sham"]):
            raise LessonError(f"{lid}: text differs from the text that was signed off")
        if not e["evidence_ref"]:
            raise LessonError(f"{lid}: no evidence run")
        if len(e["statement"].split()) > MAX_WORDS:
            raise LessonError(f"{lid}: statement is over {MAX_WORDS} words")
        if e["scope"] != FAMILY[e["quirk_id"]][0]:
            raise LessonError(f"{lid}: scope {e['scope']!r} is not the in-scope family of {e['quirk_id']}")
        out.append(Lesson(lid, e["quirk_id"], e["scope"], e["statement"], e["sham"], tuple(e["key_terms"]),
                          tuple(e["evidence_ref"]), sign["by"], sign["date"]))
    if len({x.scope for x in out}) != len(out):
        raise LessonError("more than one lesson for the same scope")
    return out


def digest(path: Path | None = None) -> str:
    return hashlib.sha256(Path(path or LESSONS_PATH).read_bytes()).hexdigest()


def for_scope(spec: TaskSpec) -> Lesson | None:
    """The lesson whose scope is this task's API family. Scope is caller-enforced (SPEC §4.3)."""
    return next((x for x in load() if x.scope == spec.family), None)
