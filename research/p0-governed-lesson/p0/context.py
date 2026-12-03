"""Context providers: the only thing that differs between arms (SPEC §4).

Every arm's context reaches the model through the same channel: appended to the first user
message under the same heading. A0 appends nothing. A1–A4, A2 sham and the oracle arm are
added with the lessons PR; until then asking for them is an error, not a silent A0.
"""

from __future__ import annotations

import hashlib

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


PROVIDERS = {"A0": NoContext}


def provider(arm: str) -> Provider:
    if arm not in PROVIDERS:
        raise NotImplementedError(f"arm {arm} is not available yet (lessons PR)")
    return PROVIDERS[arm]()


def compose(prompt: str, context: str | None) -> str:
    return prompt if not context else prompt + NOTES_HEADING + context.strip() + "\n"


def sha256(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()
