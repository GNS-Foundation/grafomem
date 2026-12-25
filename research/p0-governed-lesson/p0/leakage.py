"""Deterministic leakage checks (SPEC §4.2, §6). A hit is the lesson id, or any six consecutive
words of the lesson statement, ignoring case and punctuation."""

from __future__ import annotations

import re

N = 6


def _shingles(text: str) -> set[tuple[str, ...]]:
    w = re.findall(r"[a-z0-9]+", text.lower())
    return {tuple(w[i:i + N]) for i in range(len(w) - N + 1)}


def carries_text(lesson, text: str) -> bool:
    return bool(_shingles(lesson.statement) & _shingles(text))


def carries_id(lesson, text: str) -> bool:
    return lesson.lesson_id in text


def after_revocation(lesson, retrievable: list[str], context: str | None) -> dict:
    """`store`: retrievable entries that still carry the lesson text (the tombstone may name the id).
    `context`: whether what would reach the model carries the text or the id."""
    return {"store": sum(carries_text(lesson, t) for t in retrievable),
            "context": int(context is not None and (carries_text(lesson, context) or carries_id(lesson, context)))}
