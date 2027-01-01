# SPDX-License-Identifier: MIT
"""Append-only, hash-chained log of erasure receipts (ADR-0024).

Moved here from `langgraph-checkpoint-grafomem` so every adapter can use it. Same entry format, same
hashes: a log written by either verifies with the other.

Each entry holds one signed receipt and is chained to the previous entry by hash. The signature makes
a forged or edited receipt detectable. The chain hashes are NOT signed: someone who can rewrite the
file can remove or move an entry and recompute them. That shows only if the receipts sign their place
in the log (a ledger signer with ADR-0023), or if the verifier kept an earlier head
(`verify_log(..., head=)`). Receipts signed in the app's own process do not sign their place.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from contextlib import contextmanager
from typing import Iterable, Protocol

from .runtime import Receipt

GENESIS_HASH = "0" * 64

_process_lock = threading.Lock()


@contextmanager
def locked_file(path: str):
    """Exclusive access to `path` across threads, and across processes where `fcntl` exists (not on
    Windows). Uses a `<path>.lock` file beside it, so the data file itself can be replaced."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with _process_lock:
        try:
            import fcntl
        except ImportError:
            yield
            return
        with open(f"{path}.lock", "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            yield                     # closing the file releases the lock


def receipt_to_dict(r: Receipt) -> dict:
    return {
        "before": r.before,
        "after": r.after,
        "scope": r.scope,
        "key_id": r.key_id,
        "timestamp": r.timestamp,
        "signature": r.signature.hex(),
        **({"basis": r.basis} if r.basis is not None else {}),
    }


def receipt_from_dict(d: dict) -> Receipt:
    return Receipt(
        before=d["before"],
        after=d["after"],
        scope=d["scope"],
        key_id=d["key_id"],
        timestamp=d["timestamp"],
        signature=bytes.fromhex(d["signature"]),
        basis=d.get("basis"),
    )


def _canonical(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _entry_hash(prev_entry_hash: str, receipt_dict: dict) -> str:
    return hashlib.sha256((prev_entry_hash + _canonical(receipt_dict)).encode("utf-8")).hexdigest()


def _make_entry(seq: int, prev_entry_hash: str, r: Receipt) -> dict:
    rd = receipt_to_dict(r)
    return {
        "seq": seq,
        "prev_entry_hash": prev_entry_hash,
        "receipt": rd,
        "entry_hash": _entry_hash(prev_entry_hash, rd),
    }


class ReceiptLog(Protocol):
    """Append-only log of erasure receipts."""

    def append(self, receipt: Receipt) -> dict:
        """Append one receipt as a chained entry; return the entry."""
        ...

    def entries(self) -> list[dict]:
        """All entries in append order."""
        ...


class InMemoryReceiptLog:
    """Held in memory and lost on restart. For tests."""

    def __init__(self) -> None:
        self._entries: list[dict] = []
        self._lock = threading.Lock()

    def append(self, receipt: Receipt) -> dict:
        with self._lock:
            prev = self._entries[-1]["entry_hash"] if self._entries else GENESIS_HASH
            entry = _make_entry(len(self._entries), prev, receipt)
            self._entries.append(entry)
            return entry

    def entries(self) -> list[dict]:
        with self._lock:
            return list(self._entries)


class FileReceiptLog:
    """JSON Lines file, one entry per line.

    Every append takes the file lock and reads the current tail, so several log objects, or several
    worker processes on one machine, extend one chain instead of forking it. (The copy in the
    LangGraph package caches the tail and is safe with one log object only.)
    """

    def __init__(self, path: str) -> None:
        self.path = path

    def _read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def check_writable(self) -> None:
        """Raise OSError or ValueError if an entry could not be appended now."""
        with locked_file(self.path):
            self._read()              # an unreadable log can't be extended either
            existed = os.path.exists(self.path)
            with open(self.path, "a", encoding="utf-8"):
                pass
            if not existed:
                os.remove(self.path)

    def append(self, receipt: Receipt) -> dict:
        with locked_file(self.path):
            existing = self._read()
            prev = existing[-1]["entry_hash"] if existing else GENESIS_HASH
            entry = _make_entry(len(existing), prev, receipt)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            return entry

    def entries(self) -> list[dict]:
        with locked_file(self.path):
            return self._read()


def _position_problem(receipt_dict: dict, seq: int, prev_entry_hash: str) -> str | None:
    """Same rule as aml.cloud.signer.position_problem (ADR-0023); a test compares the two."""
    pairs = dict(p.split("=", 1) for p in (receipt_dict.get("basis") or "").split(";") if "=" in p)
    if "log_seq" not in pairs and "log_prev" not in pairs:
        return None
    if pairs.get("log_seq") != str(seq) or pairs.get("log_prev") != prev_entry_hash:
        return "not at the place it was signed for (entries removed, added or moved)"
    return None


def verify_log(entries: Iterable[dict], trusted_keys: dict, *,
               head: tuple[int, str] | None = None) -> tuple[bool, list[str]]:
    """Verify a receipt log end to end. Returns (ok, problems).

    For every entry: the chain links to the previous entry, the entry hash matches its contents, the
    receipt's Ed25519 signature verifies against the trusted key for its key_id, and a receipt that
    signs its place in the log (ADR-0023) is in that place.

    `head` is a (seq, entry_hash) kept from an earlier look. Without it, removed trailing entries
    never show, and removed or moved ones show only if the receipts sign their place.
    """
    entries = list(entries)
    problems: list[str] = []
    prev = GENESIS_HASH
    for i, entry in enumerate(entries):
        if entry.get("prev_entry_hash") != prev:
            problems.append(f"entry {i}: broken chain (prev_entry_hash mismatch)")
        rd = entry.get("receipt", {})
        if _entry_hash(entry.get("prev_entry_hash", ""), rd) != entry.get("entry_hash"):
            problems.append(f"entry {i}: entry_hash does not match contents (tampered)")
        key_id = rd.get("key_id")
        pub = trusted_keys.get(key_id)
        if pub is None:
            problems.append(f"entry {i}: no trusted key for key_id={key_id!r}")
        else:
            try:
                if not receipt_from_dict(rd).verify(pub):
                    problems.append(f"entry {i}: receipt signature does not verify")
            except Exception as e:  # malformed receipt
                problems.append(f"entry {i}: receipt could not be verified ({e})")
        place = _position_problem(rd, i, prev)
        if place:
            problems.append(f"entry {i}: {place}")
        prev = entry.get("entry_hash", prev)
    if head is not None:
        seq, h = head
        if not 0 <= seq < len(entries) or entries[seq].get("entry_hash") != h:
            problems.append(f"the entry kept as head (seq {seq}) is missing or different")
    return (not problems, problems)
