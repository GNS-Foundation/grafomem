"""Context providers: the only thing that differs between arms (SPEC §4).

Every arm's context reaches the model through the same channel: appended to the first user
message under the same heading. A0 appends nothing; `oracle` pastes the signed lesson (SPEC §5);
A2 pastes its length-matched sham. Both only inside the lesson's scope. A1, A3 and A4 do not
exist yet: asking for them is an error, not a silent A0.
"""

from __future__ import annotations

import hashlib

from .lessons import for_scope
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


class _Scoped(Provider):
    """Supplies one text of the lesson that matches the task's API family, or nothing."""
    supplied = "?"

    def text(self, lesson) -> str:
        raise NotImplementedError

    def context(self, spec):
        lesson = for_scope(spec)
        if lesson is None:
            return None, {"arm": self.arm, "supplied": None, "reason": f"no lesson in scope for {spec.family}"}
        return self.text(lesson), {"arm": self.arm, "supplied": self.supplied, "lesson_id": lesson.lesson_id,
                                   "reason": f"scope {lesson.scope} matches"}


class Oracle(_Scoped):
    arm, supplied = "oracle", "lesson"

    def text(self, lesson):
        return lesson.statement


class Sham(_Scoped):
    arm, supplied = "A2", "sham"

    def text(self, lesson):
        return lesson.sham


PROVIDERS = {"A0": NoContext, "A2": Sham, "oracle": Oracle}


def provider(arm: str) -> Provider:
    if arm not in PROVIDERS:
        raise NotImplementedError(f"arm {arm} is not available yet")
    return PROVIDERS[arm]()


def compose(prompt: str, context: str | None) -> str:
    return prompt if not context else prompt + NOTES_HEADING + context.strip() + "\n"


def sha256(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()
