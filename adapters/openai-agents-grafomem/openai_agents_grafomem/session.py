"""`GrafomemSession`: the session you already use, plus `erase()`."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone

from agents import SQLiteSession
from agents.items import TResponseInputItem
from agents.memory import Session, SessionSettings, await_session_mutation

from grafomem.receipt_signer import PendingReceipts, ReceiptPending, ReceiptSigner
from grafomem.runtime import Receipt

# `before` of a receipt for a session that held nothing.
EMPTY_SESSION_DIGEST = "sha256:empty"
DIGEST_PREFIX = "items-sha256:"

# get_items(None) applies the session's own history limit, so reading everything needs a number.
# This is the value the SDK itself uses for that.
_ALL_ITEMS = 2_147_483_647


class EraseIncomplete(RuntimeError):
    """Items were still in the session after it was cleared. Nothing was signed."""


def items_digest(items: list[TResponseInputItem]) -> str:
    """Digest of a session's items, in order: sha256 over one sha256 line per item, each item as
    JSON with sorted keys."""
    if not items:
        return EMPTY_SESSION_DIGEST
    lines = [
        hashlib.sha256(json.dumps(i, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        for i in items
    ]
    return DIGEST_PREFIX + hashlib.sha256("\n".join(lines).encode("ascii")).hexdigest()


def _check_supported(inner: Session) -> None:
    # Exact types, not isinstance: a subclass can hide items from get_items() (branches, expiry,
    # encryption), and then the digest would leave them out.
    if type(inner) is SQLiteSession:
        return
    try:
        from agents.extensions.memory import SQLAlchemySession
    except ImportError:               # the SDK's sqlalchemy extra is not installed
        pass
    else:
        if type(inner) is SQLAlchemySession:
            dialect = inner.engine.dialect.name
            if dialect in ("postgresql", "sqlite"):
                return
            raise TypeError(f"SQLAlchemySession on {dialect} is not tested yet; use PostgreSQL or SQLite")
    raise TypeError(
        f"{type(inner).__name__} is not supported. Supported: SQLiteSession, and SQLAlchemySession on "
        "PostgreSQL or SQLite. To combine with EncryptedSession or OpenAIResponsesCompactionSession, "
        "wrap the store in GrafomemSession first and pass that to them."
    )


class GrafomemSession:
    """Wraps a session. The four session methods pass through; `erase()` deletes the session's
    items and returns a signed receipt.

    `clear_session()` gives no receipt: the SDK also calls it while compacting history, and writes
    items back afterwards.
    """

    def __init__(self, inner: Session, *, signer: ReceiptSigner, pending_path: str | None = None) -> None:
        _check_supported(inner)
        if any(c in inner.session_id for c in "|\r\n"):
            # the signed text separates its fields with "|"
            raise ValueError("session_id must not contain '|' or a line break")
        self.inner = inner
        self._signer = signer
        self._pending = PendingReceipts(
            pending_path or os.environ.get("GRAFOMEM_RECEIPT_PENDING", "grafomem_receipts_pending.jsonl")
        )
        self._lock = asyncio.Lock()   # no write through this object can land inside an erase

    @property
    def session_id(self) -> str:
        return self.inner.session_id

    @property
    def session_settings(self) -> SessionSettings | None:
        return self.inner.session_settings

    @session_settings.setter
    def session_settings(self, value: SessionSettings | None) -> None:
        self.inner.session_settings = value

    async def get_items(self, limit: int | None = None) -> list[TResponseInputItem]:
        return await self.inner.get_items(limit)

    async def add_items(self, items: list[TResponseInputItem]) -> None:
        async with self._lock:
            await self.inner.add_items(items)

    async def pop_item(self) -> TResponseInputItem | None:
        async with self._lock:
            return await self.inner.pop_item()

    async def clear_session(self) -> None:
        async with self._lock:
            await self.inner.clear_session()

    async def erase(self) -> Receipt:
        """Delete every item of this session and return a signed receipt.

        Raises:
            SignerUnavailable: a receipt can't be issued now. Nothing was deleted.
            EraseIncomplete: items were left after the delete. Nothing was signed.
            ReceiptPending: the items are gone, but signing failed. The claim is in the pending
                file; `PendingReceipts(path).flush(signer)` retries it.
        """
        async with self._lock:
            await asyncio.to_thread(self._signer.preflight)
            before = items_digest(await self.inner.get_items(_ALL_ITEMS))
            # From here on, a cancelled caller must not leave deleted items without a record.
            return await await_session_mutation(self._delete_and_sign(before))

    async def _delete_and_sign(self, before: str) -> Receipt:
        await self.inner.clear_session()
        left = await self.inner.get_items(_ALL_ITEMS)
        if left:
            raise EraseIncomplete(f"{len(left)} item(s) in session {self.session_id!r} after the delete; "
                                  "is an agent still running on it?")
        erased_at = datetime.now(timezone.utc).isoformat()
        try:
            receipt, _ = await asyncio.to_thread(
                self._signer.sign_and_record, before, "erased", self.session_id, erased_at)
        except Exception as e:        # whatever went wrong, the items are already gone
            await asyncio.to_thread(self._pending.add, self.session_id, before, "erased", erased_at, str(e))
            raise ReceiptPending(self.session_id, self._pending.path, e) from e
        return receipt
