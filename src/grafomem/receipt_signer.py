# SPDX-License-Identifier: MIT
"""Who signs an erasure receipt, and who may write the log (ADR-0020, ADR-0024).

Moved here from `langgraph-checkpoint-grafomem` so every adapter can use it.

- `LocalReceiptSigner`: the key and the log live in the app's own process.
- `RemoteReceiptSigner`: the app holds neither. It posts its claim to a ledger signer
  (`grafomem signer`), which signs with its own key and appends to its own log.

On both paths here the signer checks nothing about the store, and the receipt's signed `basis` says so:
every claim is `caller`. The store-observed path (ADR-0021) reads LangGraph tables only and stays in
the LangGraph package, as does `RemoteKeyStore`.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Protocol

from .receipt_log import ReceiptLog, locked_file, receipt_from_dict
from .runtime import Receipt, format_basis


class SignerUnavailable(RuntimeError):
    """A receipt can't be issued right now. Before a delete, this means: delete nothing."""


class SignerRefused(SignerUnavailable):
    """The signer answered but refused to sign."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"signer refused ({code}): {detail}")
        self.code = code
        self.detail = detail


class ReceiptPending(RuntimeError):
    """The data WAS erased, but the receipt could not be signed or recorded. The claim is in the
    pending file; call `PendingReceipts(path).flush(signer)` once the signer is back."""

    def __init__(self, scope: str, marker_path: str, cause: Exception) -> None:
        super().__init__(f"{scope!r} erased but unreceipted: {cause} (pending marker at {marker_path})")
        self.scope = scope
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
    """Same-process signer. Holds the Ed25519 private key and the log.

    `log` is required: a default in-memory log would lose the record on restart without a word.
    """

    kind = "local"

    def __init__(self, private_key, key_id: str, log: ReceiptLog) -> None:
        self._priv = private_key
        self.key_id = key_id
        self._log = log

    def preflight(self) -> None:
        check = getattr(self._log, "check_writable", None)
        if check is not None:
            try:
                check()
            except (OSError, ValueError) as e:
                raise SignerUnavailable(f"receipt log is not usable: {e}") from e

    def public_key(self):
        return self._priv.public_key()

    def sign_and_record(self, before, after, scope, caller_erased_at=None):
        fields = dict(before=before, after=after, scope=scope, key_id=self.key_id,
                      timestamp=datetime.now(timezone.utc).isoformat(),
                      basis=format_basis({"before": "caller", "scope": "caller", "after": "caller",
                                          "key": "caller" if after.startswith("key_destroyed:") else "none"}))
        rcpt = Receipt(signature=self._priv.sign(Receipt(signature=b"", **fields).payload()), **fields)
        return rcpt, self._log.append(rcpt)

    def entries(self) -> list[dict]:
        return self._log.entries()


class RemoteReceiptSigner:
    """Posts claims to a ledger signer. Holds no private key and no log handle."""

    kind = "remote"

    def __init__(self, url: str, token: str, *, timeout: float = 5.0, caller: str = "grafomem") -> None:
        self.url = url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self.caller = caller
        self.key_id: str = ""          # learned at preflight
        self._public_key = None

    def _request(self, method: str, path: str, body: dict | None = None):
        import urllib.error
        import urllib.request
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": f"Bearer {self._token}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            raw = e.read()
            if e.code == 409:
                try:
                    d = json.loads(raw.decode()).get("detail", {})
                    code, detail = d.get("code", "refused"), d.get("detail", "")
                except (ValueError, AttributeError):
                    code, detail = "refused", raw[:200].decode(errors="replace")
                raise SignerRefused(code, detail) from e
            raise SignerUnavailable(f"signer {path} → HTTP {e.code}: {raw[:200]!r}") from e
        except (OSError, ValueError) as e:      # URLError is an OSError
            raise SignerUnavailable(f"signer {path} unreachable: {e}") from e

    def preflight(self) -> None:
        h = self._request("GET", "/v1/sign/health")
        if not h.get("ok") or not h.get("key_id") or not h.get("public_key"):
            raise SignerUnavailable(f"signer health malformed: {h}")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        self.key_id = h["key_id"]
        self._public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(h["public_key"]))

    def public_key(self):
        if self._public_key is None:
            self.preflight()
        return self._public_key

    def sign_and_record(self, before, after, scope, caller_erased_at=None):
        pub = self.public_key()
        r = self._request("POST", "/v1/sign/receipt", {
            "before": before, "after": after, "scope": scope,
            "caller": self.caller, "caller_erased_at": caller_erased_at, "receipt_version": 2,
        })
        try:
            rcpt, entry = receipt_from_dict(r["receipt"]), r["entry"]
        except (KeyError, TypeError, ValueError) as e:
            raise SignerUnavailable(f"signer returned a malformed receipt: {e!r}") from e
        # the signer must have signed OUR claim, with the key learned at preflight
        if (rcpt.before, rcpt.after, rcpt.scope, rcpt.key_id) != (before, after, scope, self.key_id) \
                or not rcpt.verify(pub):
            raise SignerUnavailable("signer returned a receipt that is not our claim under its own key")
        return rcpt, entry

    def entries(self) -> list[dict]:
        return self._request("GET", "/v1/sign/entries")


class PendingReceipts:
    """JSON Lines file of erasures that happened but have no receipt yet. A to-do list, not a log."""

    def __init__(self, path: str) -> None:
        self.path = path

    def _read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def add(self, scope: str, before: str, after: str, erased_at: str, cause: str) -> None:
        with locked_file(self.path):
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"scope": scope, "before": before, "after": after,
                                     "erased_at": erased_at, "cause": cause}) + "\n")
                fh.flush()
                os.fsync(fh.fileno())

    def items(self) -> list[dict]:
        with locked_file(self.path):
            return self._read()

    def flush(self, signer: ReceiptSigner) -> int:
        """Receipt every pending erasure through `signer`. Returns how many were receipted; the rest
        stay pending. A crash half-way can receipt one twice, never lose one."""
        items = self.items()
        if not items:
            return 0
        signer.preflight()
        done = []
        for it in items:
            try:
                signer.sign_and_record(it["before"], it["after"], it["scope"], caller_erased_at=it["erased_at"])
                done.append(it)
            except (SignerUnavailable, OSError, ValueError):
                pass
        with locked_file(self.path):
            # re-read: another worker may have added items while we were signing
            remaining = self._read()
            for it in done:
                if it in remaining:
                    remaining.remove(it)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.writelines(json.dumps(it) + "\n" for it in remaining)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        return len(done)
