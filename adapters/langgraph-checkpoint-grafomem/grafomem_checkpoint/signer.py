"""
Receipt signers — who signs an erasure receipt, and who may write the log (ADR-0020, C4).

Through 1.2.x the saver signed receipts with the SAME Ed25519 key that signs every
checkpoint, and appended to a log file it opened itself. A buggy or compromised caller could
therefore produce a receipt that verifies, because the signer was legitimate. The chain
detects tampering after the fact; it does not detect a legitimately signed lie.

Two signers:

- `LocalReceiptSigner` — today's behaviour, now named. The receipt key and the log live in
  the saver's process. Receipts carry `key_id` so a verifier can tell which key signed.
- `RemoteReceiptSigner` — the saver holds NO receipt key and NO log handle. It posts the
  claim to a ledger signer (`grafomem signer`, or the Cloud's) over HTTPS with a bearer
  token; the signer signs with ITS key, appends to ITS log, returns the entry. The signer's
  public key is learned at pre-flight and added to the serializer's trusted keys so
  `Receipt.verify` and `verify_log` work unchanged.

What a receipt attests (ADR-0021): every receipt is v2 and carries a signed `basis` — per claim,
`signer`, `caller` or `none`. A signer without a store handle signs the caller's claim and the
basis says `caller`. A signer WITH a read-only store handle (`store_observed` at preflight) is
used in two steps: `begin_erasure` (the signer digests the thread itself, returns a ticket it
signed) → the delete → `complete_erasure` (the signer reads the thread back and signs only if it
is gone). `RemoteKeyStore` makes the signer the key authority so `key_destroyed:<fp>` is checked
too.

Failure semantics (F1, fail closed): `delete_thread` calls `preflight()` BEFORE deleting —
a signer that is down means the delete is refused (`SignerUnavailable`). If the signer
fails between the delete and the sign (rare), the erasure is real and unreceipted: the saver
writes a local `pending` marker and raises `ReceiptPending`; `flush_pending()` retries, and
the eventual entry carries `caller_erased_at` ≠ `recorded_at`, visibly. With
`allow_unreceipted=True` the saver records the marker and returns None instead of raising.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from typing import Optional, Protocol

from grafomem.runtime import Receipt, format_basis

from .receipt_log import ReceiptLog, InMemoryReceiptLog
from .thread_keys import KeyStoreConflict


class SignerUnavailable(RuntimeError):
    """The receipt signer cannot be reached: the erasure is refused (fail closed)."""


class SignerRefused(SignerUnavailable):
    """The signer was reachable but refused to sign, because what it observed contradicts the
    claim (thread still present, key not destroyed, ticket reused...). Subclass of
    SignerUnavailable so every existing fail-closed path treats it the same way."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"signer refused ({code}): {detail}")
        self.code = code
        self.detail = detail


class ReceiptPending(RuntimeError):
    """The thread WAS erased but the receipt could not be signed/recorded; a pending marker
    was written. Call `saver.flush_pending()` once the signer is back."""

    def __init__(self, thread_id: str, marker_path: str, cause: Exception) -> None:
        super().__init__(f"thread {thread_id!r} erased but unreceipted: {cause} (pending marker at {marker_path})")
        self.thread_id = thread_id
        self.marker_path = marker_path
        self.cause = cause


class ReceiptSigner(Protocol):
    key_id: str

    def preflight(self) -> None:
        """Raise SignerUnavailable if a receipt could not be issued right now."""
        ...

    def sign_and_record(self, before: str, after: str, scope: str,
                        caller_erased_at: str | None = None) -> tuple[Receipt, dict]:
        """Sign the claim and append it; return (receipt, log entry)."""
        ...

    def public_key(self):
        """The verifying key for `key_id`."""
        ...

    def entries(self) -> list[dict]: ...


class LocalReceiptSigner:
    """Same-process signer (pre-1.3.0 behaviour, named). Holds the key and the log."""

    def __init__(self, private_key, key_id: str, log: ReceiptLog | None = None) -> None:
        self._priv = private_key
        self.key_id = key_id
        self._log = log if log is not None else InMemoryReceiptLog()
        self.kind = "local"

    def preflight(self) -> None:
        return None

    def public_key(self):
        return self._priv.public_key()

    def sign_and_record(self, before, after, scope, caller_erased_at=None):
        # Same process, same key holder as the caller: every claim is the caller's, and the
        # v2 receipt says so inside its signature.
        timestamp = datetime.now(timezone.utc).isoformat()
        basis = format_basis({"before": "caller", "scope": "caller", "after": "caller",
                              "key": "caller" if after.startswith("key_destroyed:") else "none"})
        unsigned = Receipt(before=before, after=after, scope=scope, key_id=self.key_id,
                           timestamp=timestamp, signature=b"", basis=basis)
        rcpt = Receipt(before=before, after=after, scope=scope, key_id=self.key_id,
                       timestamp=timestamp, signature=self._priv.sign(unsigned.payload()), basis=basis)
        entry = self._log.append(rcpt)
        return rcpt, entry

    def entries(self) -> list[dict]:
        return self._log.entries()


class RemoteReceiptSigner:
    """Posts claims to a ledger signer. Holds no private key and no log handle."""

    def __init__(self, url: str, token: str, *, timeout: float = 5.0, caller: str | None = None) -> None:
        self.url = url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self.caller = caller or "langgraph-checkpoint-grafomem"
        self.key_id: str = ""          # learned at preflight
        self._public_key = None
        self.kind = "remote"
        self.store_observed = False    # learned at preflight (ADR-0021)
        self.key_authority = False

    # -- transport ---------------------------------------------------------------
    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        import urllib.request
        import urllib.error
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self._token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read()
            if e.code == 409:
                try:
                    d = json.loads(body.decode()).get("detail", {})
                    raise SignerRefused(d.get("code", "refused"), d.get("detail", "")) from e
                except (ValueError, AttributeError):
                    raise SignerRefused("refused", body[:200].decode(errors="replace")) from e
            raise SignerUnavailable(f"signer {path} → HTTP {e.code}: {body[:200]!r}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SignerUnavailable(f"signer {path} unreachable: {e}") from e

    def preflight(self) -> None:
        h = self._request("GET", "/v1/sign/health")
        if not h.get("ok") or not h.get("key_id") or not h.get("public_key"):
            raise SignerUnavailable(f"signer health malformed: {h}")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        self.key_id = h["key_id"]
        self._public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(h["public_key"]))
        self.store_observed = bool(h.get("store_observed"))
        self.key_authority = bool(h.get("key_authority"))

    def public_key(self):
        if self._public_key is None:
            self.preflight()
        return self._public_key

    def _verified(self, r: dict) -> tuple[Receipt, dict]:
        rd = r["receipt"]
        rcpt = Receipt(before=rd["before"], after=rd["after"], scope=rd["scope"], key_id=rd["key_id"],
                       timestamp=rd["timestamp"], signature=bytes.fromhex(rd["signature"]),
                       basis=rd.get("basis"))
        # never trust a receipt we did not verify against the key we learned at preflight
        if rd["key_id"] != self.key_id or not rcpt.verify(self._public_key):
            raise SignerUnavailable("signer returned a receipt that does not verify against its own key")
        return rcpt, r["entry"]

    def sign_and_record(self, before, after, scope, caller_erased_at=None):
        """Caller-claim path: the signer checks nothing and the v2 receipt says `caller` for
        every claim. (A 0.6.0 signer ignores receipt_version and returns v1, which also reads
        as caller-asserted.)"""
        if self._public_key is None:
            self.preflight()
        return self._verified(self._request("POST", "/v1/sign/receipt", {
            "before": before, "after": after, "scope": scope,
            "caller": self.caller, "caller_erased_at": caller_erased_at, "receipt_version": 2,
        }))

    def begin_erasure(self, thread_id: str) -> dict:
        """Store-observed path, step 1 (before the delete): the signer reads the thread itself
        and returns a ticket it signed. Raises SignerUnavailable / SignerRefused — the caller
        must not delete in that case."""
        if self._public_key is None:
            self.preflight()
        t = self._request("POST", "/v1/sign/erasure/begin", {"thread_id": thread_id, "caller": self.caller})
        if t.get("ticket", {}).get("thread_id") != thread_id or not t.get("ticket_sig"):
            raise SignerUnavailable(f"signer returned a malformed ticket: {t}")
        return t

    def complete_erasure(self, ticket: dict, after: str, caller_erased_at: str | None = None):
        """Store-observed path, step 2 (after the delete): the signer reads the thread back
        and checks the key claim, then signs."""
        if self._public_key is None:
            self.preflight()
        return self._verified(self._request("POST", "/v1/sign/erasure/complete", {
            "ticket": ticket["ticket"], "ticket_sig": ticket["ticket_sig"], "after": after,
            "caller": self.caller, "caller_erased_at": caller_erased_at,
        }))

    def entries(self) -> list[dict]:
        return self._request("GET", "/v1/sign/entries")


class PendingReceipts:
    """Local JSONL of erasures that happened but could not be receipted (remote signer
    failed after the delete). Not a receipt log: a to-do list that `flush_pending` drains."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()

    def add(self, thread_id: str, before: str, after: str, erased_at: str, cause: str,
            ticket: dict | None = None) -> None:
        with self._lock:
            d = os.path.dirname(self.path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                item = {"thread_id": thread_id, "before": before, "after": after,
                        "erased_at": erased_at, "cause": cause}
                if ticket is not None:
                    item["ticket"] = ticket      # signer-issued; completes the store-observed receipt later
                fh.write(json.dumps(item) + "\n")
                fh.flush()
                os.fsync(fh.fileno())

    def drain(self) -> list[dict]:
        with self._lock:
            if not os.path.exists(self.path):
                return []
            with open(self.path, "r", encoding="utf-8") as fh:
                items = [json.loads(l) for l in fh if l.strip()]
            return items

    def rewrite(self, remaining: list[dict]) -> None:
        with self._lock:
            with open(self.path, "w", encoding="utf-8") as fh:
                for it in remaining:
                    fh.write(json.dumps(it) + "\n")
                fh.flush()
                os.fsync(fh.fileno())


class RemoteKeyStore:
    """KeyStore whose only copy of each wrapped per-thread DEK lives at the ledger signer
    (ADR-0021, F3). The signer writes the tombstone in its own store, so at receipt time it
    checks `key_destroyed:<fp>` against its own record instead of taking the caller's word.

    Opt-in: `ThreadKeyManager(master_key_hex, key_store=RemoteKeyStore(url, token))`. Cost: one
    signer round trip per thread per process the first time a thread's key is needed (the
    manager caches the DEK after that). Limit: the DEK is in this process's memory while the
    thread is live; `key=signer` in a receipt means the signer's authoritative copy is
    destroyed, not that no copy can exist anywhere.
    """

    def __init__(self, url: str, token: str, *, timeout: float = 5.0) -> None:
        self._t = RemoteReceiptSigner(url, token, timeout=timeout)   # reuse its transport

    @staticmethod
    def _path(thread_id: str) -> str:
        from urllib.parse import quote
        return "/v1/keys/" + quote(thread_id, safe="")

    def get(self, thread_id: str) -> Optional[dict]:
        return self._t._request("GET", self._path(thread_id)).get("record")

    def put(self, thread_id: str, record: dict) -> None:
        try:
            self._t._request("PUT", self._path(thread_id), {"wrapped": record["wrapped"], "fp": record["fp"]})
        except SignerRefused as e:
            raise KeyStoreConflict(e.detail) from e

    def tombstone(self, thread_id: str, fingerprint: str) -> None:
        self._t._request("POST", self._path(thread_id) + "/tombstone", {})
