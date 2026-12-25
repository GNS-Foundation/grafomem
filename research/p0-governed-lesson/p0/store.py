"""The governed lesson store used by A2, A3 and A4 (SPEC §4, §4.2, §4.3).

It holds every admitted lesson in GRAFOMEM's own SUPERSESSION_CHAIN reference backend
(`src/aml/backends/supersession_chain.py`, from this checkout). Revocation is
`supersede(ref, tombstone)`. Scope is enforced here, by the caller, not by the store.

The loader asks `retrieve()` for everything current and then selects by scope, so ranking plays
no part and the backend gets a constant embedder. Needs numpy; nothing else in P0 does.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from . import lessons, leakage
from .spec import TaskSpec

SRC = Path(__file__).resolve().parents[3] / "src"
STORE_FILES = ("aml/backends/interface.py", "aml/backends/vector_only.py", "aml/backends/supersession_chain.py")


def _aml():
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    try:
        import numpy
    except ImportError:
        raise SystemExit("P0 arms A2, A3 and A4 need numpy: python3 -m pip install numpy") from None
    from aml.backends import interface, supersession_chain
    return numpy, interface, supersession_chain


def store_digest() -> str:
    h = hashlib.sha256()
    for f in STORE_FILES:
        h.update(f.encode() + b"\0" + (SRC / f).read_bytes())
    return h.hexdigest()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class LessonStore:
    def __init__(self):
        np, self._i, chain = _aml()
        self.backend = chain.SupersessionVectorBackend(embed_fn=lambda ts: np.ones((len(ts), 1), dtype=np.float32))
        self.refs: dict[str, int] = {}

    def _meta(self, lesson, kind):
        return self._i.WriteOptions(metadata={"lesson_id": lesson.lesson_id, "scope": lesson.scope, "kind": kind})

    def admit(self, lesson, kind: str = "lesson") -> None:
        text = {"lesson": lesson.statement, "sham": lesson.sham}[kind]
        self.refs[lesson.lesson_id] = self.backend.write(text, self._meta(lesson, kind))

    def revoke(self, lesson, tombstone: str | None = None) -> None:
        """`tombstone` is only for the leaky-tombstone probe; the real one names the lesson id."""
        old = self.refs[lesson.lesson_id]
        self.refs[lesson.lesson_id] = self.backend.supersede(
            old, tombstone or f"revoked:{lesson.lesson_id}", self._meta(lesson, "tombstone"))

    def current(self) -> list:
        return self.backend.retrieve("", self._i.RetrieveOptions())

    def load(self, family: str) -> tuple[str | None, dict]:
        """The one path by which stored text reaches a prompt. A tombstone is never supplied:
        it names the lesson, and SPEC §6 counts the id as leakage."""
        m = next((m for m in self.current() if m.metadata["scope"] == family), None)
        if m is None:
            return None, {"supplied": None, "reason": f"ineligible: no admitted lesson has scope {family}"}
        base = {"lesson_id": m.metadata["lesson_id"], "store_ref": m.ref}
        if m.metadata["kind"] == "tombstone":
            return None, {**base, "supplied": None, "reason": "revoked"}
        return m.content, {**base, "supplied": m.metadata["kind"], "supplied_sha256": _sha(m.content),
                           "reason": f"scope {family} matches"}


def filled(kind: str = "lesson") -> LessonStore:
    s = LessonStore()
    for x in lessons.load():
        s.admit(x, kind)
    return s


def governed_for_family(family: str, kind: str = "lesson") -> tuple[str | None, dict]:
    text, receipt = filled(kind).load(family)
    return text, {**receipt, "store_digest": store_digest()}


def governed(spec: TaskSpec, kind: str = "lesson") -> tuple[str | None, dict]:
    return governed_for_family(spec.family, kind)


def revoked(spec: TaskSpec, tombstone=None) -> tuple[str | None, dict]:
    """Admit every lesson, apply this task's lesson once, revoke it, then load again."""
    lesson = lessons.for_scope(spec)
    if lesson is None:
        raise ValueError(f"A4 needs a lesson in scope for {spec.family}")
    s = filled()
    _, applied = s.load(spec.family)
    s.revoke(lesson, tombstone(lesson) if tombstone else None)
    text, receipt = s.load(spec.family)
    return text, {**receipt, "applied_before_revocation": applied, "store_digest": store_digest(),
                  "leakage": leakage.after_revocation(lesson, [m.content for m in s.current()], text)}
