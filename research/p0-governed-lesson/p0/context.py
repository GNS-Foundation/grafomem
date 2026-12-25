"""Context providers: the only thing that differs between arms (SPEC §4).

Every arm's context reaches the model through the same channel: appended to the first user
message under the same heading.

  A0        nothing
  A1        top-k from the static corpus (retrieval.py)
  A2        the lesson's length-matched sham, through the same store and loader as A3
  A3        the admitted lesson whose scope matches the task (store.py)
  A4        A3's lesson applied once, then revoked, then loaded again: nothing is supplied
  A3-naive  the lesson of the task's quirk with the scope check bypassed (Q4 diagnostic only)
  oracle    the signed lesson pasted in, without a store (calibration only, SPEC §5)
"""

from __future__ import annotations

import hashlib

from . import lessons, retrieval, store
from .spec import TaskSpec

NOTES_HEADING = "\n\n## Notes\n\n"


class Provider:
    arm = "?"

    def context(self, spec: TaskSpec) -> tuple[str | None, dict]:
        """Returns (text or None, receipt)."""
        raise NotImplementedError


class NoContext(Provider):
    arm = "A0"

    def context(self, spec):
        return None, {"arm": self.arm, "supplied": None, "reason": "baseline: no state"}


class Oracle(Provider):
    arm = "oracle"

    def context(self, spec):
        lesson = lessons.for_scope(spec)
        if lesson is None:
            return None, {"arm": self.arm, "supplied": None, "reason": f"no lesson in scope for {spec.family}"}
        return lesson.statement, {"arm": self.arm, "supplied": "lesson", "lesson_id": lesson.lesson_id,
                                  "supplied_sha256": sha256(lesson.statement),
                                  "reason": f"scope {lesson.scope} matches"}


class Retrieval(Provider):
    arm = "A1"

    def context(self, spec):
        text, receipt = retrieval.retrieved(spec)
        return text, {"arm": self.arm, **receipt}


class Sham(Provider):
    arm = "A2"

    def context(self, spec):
        text, receipt = store.governed(spec, "sham")
        return text, {"arm": self.arm, **receipt}


class Governed(Provider):
    arm = "A3"

    def context(self, spec):
        text, receipt = store.governed(spec)
        return text, {"arm": self.arm, **receipt}


class Revoked(Provider):
    arm = "A4"

    def context(self, spec):
        text, receipt = store.revoked(spec)
        return text, {"arm": self.arm, **receipt}


class Naive(Provider):
    arm = "A3-naive"

    def context(self, spec):
        lesson = next(x for x in lessons.load() if x.quirk_id == spec.quirk)
        text, receipt = store.governed_for_family(lesson.scope)
        return text, {"arm": self.arm, **receipt, "reason": "diagnostic: scope check bypassed"}


PROVIDERS = {p.arm: p for p in (NoContext, Retrieval, Sham, Governed, Revoked, Naive, Oracle)}


def provider(arm: str) -> Provider:
    if arm not in PROVIDERS:
        raise NotImplementedError(f"arm {arm} does not exist")
    return PROVIDERS[arm]()


def compose(prompt: str, context: str | None) -> str:
    return prompt if not context else prompt + NOTES_HEADING + context.strip() + "\n"


def sha256(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()
