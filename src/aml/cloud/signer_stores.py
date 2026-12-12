"""
What the ledger signer can observe for itself (ADR-0021).

Through 0.6.0 the signer signed whatever claim arrived: `before`, `after` and `scope` came from
the caller and nothing checked them. This module gives the signer its own eyes:

- `ThreadStore` — a READ-ONLY view of a LangGraph checkpoint store. The signer digests a
  thread's stored rows itself before the delete and reads the thread back after it. The digest
  is over the rows as stored (ciphertext included), so it needs no decryption key.
  `PostgresThreadStore` (LangGraph `PostgresSaver` tables) and `SqliteThreadStore`
  (`SqliteSaver` tables, opened `mode=ro`).
- `SignerKeyStore` — the signer as the authority for per-thread wrapped DEKs. When a saver
  uses `RemoteKeyStore`, the only stored copy of a thread's wrapped key lives here, the
  tombstone is written here, and the signer can check `key_destroyed:<fp>` against its own
  record instead of taking it on faith.

Limits, stated plainly: read-only is enforced by the database role / file mode the operator
gives the signer (a Postgres role with SELECT only; a file the signer can open read-only), and
the session is additionally put in READ ONLY mode as defence in depth. The signer sees the
store it is pointed at; a saver writing to a DIFFERENT store than the signer reads is a
misconfiguration the signer cannot detect beyond "the thread was never there" (empty digest).
A key held in the caller's memory, or copied by it, is beyond any signer's sight: `key=signer`
means the signer's authoritative copy is destroyed, not that no copy exists anywhere.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import Optional, Protocol

EMPTY_THREAD_DIGEST = "sha256:empty"
STORE_DIGEST_PREFIX = "store-sha256:"


def digest_rows(rows_by_table: dict[str, list[str]]) -> tuple[str, dict[str, int]]:
    """Digest a thread's stored rows. Each row arrives as a canonical text form; the digest is
    sha256 over the sorted lines `table|sha256(row)`. Returns (digest, row counts per table).
    A thread with no rows in any table digests to EMPTY_THREAD_DIGEST."""
    lines: list[str] = []
    counts: dict[str, int] = {}
    for table in sorted(rows_by_table):
        rows = rows_by_table[table]
        counts[table] = len(rows)
        for r in rows:
            lines.append(f"{table}|{hashlib.sha256(r.encode('utf-8')).hexdigest()}")
    if not lines:
        return EMPTY_THREAD_DIGEST, counts
    lines.sort()
    return STORE_DIGEST_PREFIX + hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest(), counts


class ThreadStore(Protocol):
    kind: str

    def snapshot(self, thread_id: str) -> tuple[str, dict[str, int]]:
        """(digest, row counts) of every stored row of the thread, read in one snapshot."""
        ...


class PostgresThreadStore:
    """Read-only view of LangGraph PostgresSaver tables. Give the signer a role with SELECT on
    these tables and nothing else; the session also runs every read as READ ONLY."""

    kind = "postgres"
    TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

    def __init__(self, dsn: str, tables: tuple[str, ...] | None = None) -> None:
        self.dsn = dsn
        self.tables = tuple(tables or self.TABLES)
        for t in self.tables:
            if not t.replace("_", "").replace(".", "").isalnum():
                raise ValueError(f"bad table name {t!r}")

    def snapshot(self, thread_id: str) -> tuple[str, dict[str, int]]:
        import psycopg
        rows: dict[str, list[str]] = {}
        with psycopg.connect(self.dsn, autocommit=False) as conn:
            # one consistent snapshot across the three tables; never a write
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            for t in self.tables:
                cur = conn.execute(f"SELECT row_to_json(x)::text FROM {t} x WHERE thread_id = %s", (thread_id,))
                rows[t] = [r[0] for r in cur.fetchall()]
            conn.rollback()
        return digest_rows(rows)


class SqliteThreadStore:
    """Read-only view of LangGraph SqliteSaver tables. The file is opened `mode=ro`, so the
    signer must run where it can read the file (same host or a shared volume)."""

    kind = "sqlite"
    TABLES = ("checkpoints", "writes")

    def __init__(self, path: str, tables: tuple[str, ...] | None = None) -> None:
        self.path = path
        self.tables = tuple(tables or self.TABLES)
        for t in self.tables:
            if not t.replace("_", "").isalnum():
                raise ValueError(f"bad table name {t!r}")

    @staticmethod
    def _canon(row) -> str:
        return json.dumps([bytes(v).hex() if isinstance(v, (bytes, bytearray, memoryview)) else v for v in row],
                          separators=(",", ":"), default=str)

    def snapshot(self, thread_id: str) -> tuple[str, dict[str, int]]:
        import sqlite3
        from urllib.parse import quote
        conn = sqlite3.connect(f"file:{quote(os.path.abspath(self.path))}?mode=ro", uri=True)
        try:
            conn.execute("BEGIN")          # one read transaction = one snapshot
            rows: dict[str, list[str]] = {}
            for t in self.tables:
                cur = conn.execute(f"SELECT * FROM {t} WHERE thread_id = ? ORDER BY rowid", (thread_id,))
                rows[t] = [self._canon(r) for r in cur.fetchall()]
            conn.rollback()
        finally:
            conn.close()
        return digest_rows(rows)


def thread_store_from_url(url: str) -> ThreadStore:
    """`postgresql://…` / `postgres://…` → PostgresThreadStore; `sqlite:///path` → SqliteThreadStore."""
    if url.startswith(("postgresql://", "postgres://")):
        return PostgresThreadStore(url)
    if url.startswith("sqlite:///"):
        return SqliteThreadStore(url[len("sqlite:///"):])
    raise ValueError("GRAFOMEM_SIGNER_STORE must be postgresql://… or sqlite:///path")


# ── key authority ────────────────────────────────────────────────────────────

class KeyRecordConflict(ValueError):
    """A put would overwrite a live key or resurrect a destroyed one."""


class SignerKeyStore:
    """The signer's authoritative store of per-thread wrapped DEKs (JSON file, or memory when
    path is None). Same record shape as the adapter's FileKeyStore:
    {thread_id: {"wrapped": hex, "fp": hex, "destroyed": bool}}.

    Rules the signer enforces: a key is created once (no overwrite of a live record), and a
    destroyed key is never recreated — a thread that was crypto-erased stays erased."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._mem: dict[str, dict] = {}

    def _read(self) -> dict:
        if self.path is None:
            return self._mem
        if not os.path.exists(self.path):
            return {}
        with open(self.path, "r", encoding="utf-8") as fh:
            txt = fh.read().strip()
        return json.loads(txt) if txt else {}

    def _write(self, data: dict) -> None:
        if self.path is None:
            self._mem = data
            return
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def get(self, thread_id: str) -> Optional[dict]:
        with self._lock:
            r = self._read().get(thread_id)
            return dict(r) if r else None

    def put(self, thread_id: str, record: dict) -> dict:
        if not isinstance(record.get("wrapped"), str) or not isinstance(record.get("fp"), str):
            raise ValueError("key record needs 'wrapped' and 'fp'")
        with self._lock:
            data = dict(self._read())
            cur = data.get(thread_id)
            if cur is not None:
                if cur.get("destroyed"):
                    raise KeyRecordConflict(f"thread {thread_id!r} was crypto-erased; its key is not recreated")
                raise KeyRecordConflict(f"thread {thread_id!r} already has a key")
            data[thread_id] = {"wrapped": record["wrapped"], "fp": record["fp"], "destroyed": False}
            self._write(data)
            return dict(data[thread_id])

    def tombstone(self, thread_id: str) -> str:
        """Destroy the wrapped DEK, keep only the fingerprint. Returns the fingerprint, or
        'none' if the thread never had a key. Idempotent."""
        with self._lock:
            data = dict(self._read())
            cur = data.get(thread_id)
            if cur is None:
                return "none"
            fp = cur.get("fp", "none")
            data[thread_id] = {"destroyed": True, "fp": fp}
            self._write(data)
            return fp
