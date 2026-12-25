"""
Ledger signer — the erasure signer is not the erasure caller (ADR-0020, C4).

A signed receipt log shows whether an entry was altered after it was written, and, when the
receipts sign their own place in the log (ADR-0023), whether one was removed or moved. It cannot
prove that the process which wrote them told the truth: when the
same process holds the signing key, the log's write handle, and the delete call, a buggy or
compromised caller can sign a receipt that verifies, because the signer is legitimate.

This module is the separate process. It holds (a) the receipt private key and (b) the only
write handle to its receipt log. Callers hand it a claim; it signs with ITS key, appends,
and returns the entry. The caller holds neither key nor handle.

What it verifies, honestly (ADR-0021): by default nothing — `POST /v1/sign/receipt` signs the
caller's claim, and a v2 receipt says so in its signed `basis` (every claim `caller`). Given a
read-only store handle (GRAFOMEM_SIGNER_STORE) it observes the thread itself: `begin` digests the
stored rows and returns a ticket it signed; `complete` reads the thread back and signs only if it
is gone, with `before`, `scope` and `after` marked `signer`. Given the key authority
(GRAFOMEM_SIGNER_KEYS) it also checks `key_destroyed:<fp>` against its own tombstone. See
`signer_stores.py` for the limits.

Wire format
-----------
POST /v1/sign/receipt   {before, after, scope, caller?, caller_erased_at?}
  → 200 {receipt: {before, after, scope, key_id, timestamp, signature(hex)},
         entry:   {seq, prev_entry_hash, receipt, entry_hash,
                   signer, caller, caller_erased_at, recorded_at},
         public_key(hex)}
POST /v1/sign/erasure/begin     {thread_id, caller?}            → {ticket, ticket_sig}   (needs a store)
POST /v1/sign/erasure/complete  {ticket, ticket_sig, after, …}  → as /v1/sign/receipt, or 409 {code}
GET/PUT /v1/keys/{thread_id}, POST /v1/keys/{thread_id}/tombstone                        (key authority)
POST /v1/sign/observation {subject, state, level, evidence, observer, observed_at?, ref?, caller?}
                        → as /v1/sign/receipt                          (opt-in: GRAFOMEM_SIGNER_OBSERVATIONS)
GET  /v1/sign/health    → {ok, key_id, public_key(hex), entries, store_observed, store_kind, key_authority,
                           observations}
GET  /v1/sign/entries   → [entry, ...]           (read-only)
GET  /v1/sign/verify    → {ok, problems, entries}

The entry's `receipt` dict and chain hashing are byte-identical to the LangGraph adapter's
`receipt_log.py` (`_entry_hash = sha256(prev_entry_hash + canonical(receipt))`), so the
adapter's `verify_log(entries, trusted_keys)` verifies this log unchanged. The chain hashes alone
are not signed, so anyone can recompute them after removing an entry. Every v2 receipt therefore
also signs `log_seq` and `log_prev` in its basis (ADR-0023). Removing the LAST entries leaves a
valid shorter log: only a head kept elsewhere (`verify_entries(..., head=)`) shows that. Entry-level
annotations (`signer`, `caller`, `caller_erased_at`, `recorded_at`) are NOT inside the
chain hash — they are operator context, stated as such; the receipt's signed payload and
the chain are what an auditor checks.

Auth: every request carries `Authorization: Bearer <GRAFOMEM_SIGNER_TOKEN>`; compared in
constant time. The service refuses to start without a token unless UNSAFE_LOCAL_DEV=1.

Observation receipts (ADR-0022): a system that checked a governance state itself (for example a
control plane that probed a gateway after revoking a key) hands the signer what it observed. The
signer digests the evidence, signs a v2 receipt whose basis says `kind=observation`, the
observation level and who observed (every claim `caller`: the signer saw none of it), and appends
it to its chain. Only the digest is kept; the evidence stays with the observer. Off by default so
an erasure signer's log never mixes in other entries; run a separate signer for observations.
"""
import hashlib
import hmac
import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Optional

GENESIS_HASH = "0" * 64


# ── chain primitives (identical to the adapter's receipt_log.py) ─────────────

def canonical(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def entry_hash(prev_entry_hash: str, receipt_dict: dict) -> str:
    return hashlib.sha256((prev_entry_hash + canonical(receipt_dict)).encode("utf-8")).hexdigest()


# The receipt format lives here as well as in grafomem.runtime.Receipt, on purpose: `aml` must not
# depend on the `grafomem` import name, which a test session or an app can shadow with the
# client SDK (also `grafomem`). The adapter's tests assert the two agree byte for byte.
RECEIPT_V2_PREFIX = "grafomem-receipt-v2"
_BASIS_KEYS = ("after", "before", "key", "scope")
_BASIS_VALUES = ("signer", "caller", "none")


def format_basis(basis: dict) -> str:
    """Canonical signed text of a receipt basis: sorted `k=v` pairs joined by `;` (same as
    grafomem.runtime.format_basis)."""
    missing = [k for k in _BASIS_KEYS if k not in basis]
    if missing:
        raise ValueError(f"basis is missing {missing}")
    for k, v in basis.items():
        if k in _BASIS_KEYS and v not in _BASIS_VALUES:
            raise ValueError(f"basis {k}={v!r} not in {_BASIS_VALUES}")
        if not isinstance(v, str) or any(c in v for c in ";=|") or any(c in k for c in ";=|"):
            raise ValueError(f"basis {k}={v!r} contains a reserved character")
    return ";".join(f"{k}={basis[k]}" for k in sorted(basis))


def receipt_payload(before: str, after: str, scope: str, key_id: str, timestamp: str,
                    basis: str | None = None) -> bytes:
    """The bytes a Receipt signs: v1 without basis, v2 with it (same as
    grafomem.runtime.Receipt.payload)."""
    if basis is None:
        return f"{before}|{after}|{scope}|{key_id}|{timestamp}".encode("utf-8")
    return f"{RECEIPT_V2_PREFIX}|{before}|{after}|{scope}|{key_id}|{timestamp}|{basis}".encode("utf-8")


class ChainedJsonlLog:
    """Append-only, hash-chained JSON Lines log — the signer's write handle. One process,
    one file, one lock. On construction the file is read so a restarted signer continues
    the chain."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._last_hash = GENESIS_HASH
        self._count = 0
        existing = self._read_raw()
        if existing:
            self._count = len(existing)
            self._last_hash = existing[-1]["entry_hash"]

    def _read_raw(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        out: list[dict] = []
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    def append(self, receipt_dict: dict, annotations: dict | None = None) -> dict:
        return self.append_built(lambda seq, prev: receipt_dict, annotations)

    def append_built(self, build, annotations: dict | None = None) -> dict:
        """Append `build(seq, prev_entry_hash)`. The receipt is made while the log is locked, so it
        can sign the place it is about to take (ADR-0023)."""
        with self._lock:
            receipt_dict = build(self._count, self._last_hash)
            entry = {
                "seq": self._count,
                "prev_entry_hash": self._last_hash,
                "receipt": receipt_dict,
                "entry_hash": entry_hash(self._last_hash, receipt_dict),
            }
            if annotations:
                entry.update(annotations)   # outside the chain hash, by design (see module doc)
            d = os.path.dirname(self.path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._last_hash = entry["entry_hash"]
            self._count += 1
            return entry

    def entries(self) -> list[dict]:
        with self._lock:
            return self._read_raw()


def position_problem(receipt_dict: dict, seq: int, prev_entry_hash: str) -> str | None:
    """A receipt that signs its place in the log (ADR-0023) must be found in that place. Receipts
    from before ADR-0023, and v1 receipts, sign none and are not judged here."""
    pairs = dict(p.split("=", 1) for p in (receipt_dict.get("basis") or "").split(";") if "=" in p)
    if "log_seq" not in pairs and "log_prev" not in pairs:
        return None
    if pairs.get("log_seq") != str(seq) or pairs.get("log_prev") != prev_entry_hash:
        return "not at the place it was signed for (entries removed, added or moved)"
    return None


def head_problem(entries: list[dict], head: tuple[int, str] | None) -> str | None:
    """`head` is a (seq, entry_hash) that the verifier kept from an earlier look at the log."""
    if head is None:
        return None
    seq, h = head
    if not 0 <= seq < len(entries) or entries[seq].get("entry_hash") != h:
        return f"the entry kept as head (seq {seq}) is missing or different"
    return None


def verify_entries(entries: list[dict], public_key, *, head: tuple[int, str] | None = None) -> tuple[bool, list[str]]:
    """Chain + per-entry hash + signature + signed place, with one trusted key (the signer's own).

    Removed trailing entries show only against `head`, a (seq, entry_hash) kept elsewhere."""
    from cryptography.exceptions import InvalidSignature
    problems: list[str] = []
    prev = GENESIS_HASH
    for i, e in enumerate(entries):
        if e.get("prev_entry_hash") != prev:
            problems.append(f"entry {i}: broken chain (prev_entry_hash mismatch)")
        rd = e.get("receipt", {})
        if entry_hash(e.get("prev_entry_hash", ""), rd) != e.get("entry_hash"):
            problems.append(f"entry {i}: entry_hash does not match contents (tampered)")
        try:
            public_key.verify(bytes.fromhex(rd["signature"]),
                              receipt_payload(rd["before"], rd["after"], rd["scope"], rd["key_id"], rd["timestamp"],
                                              rd.get("basis")))
        except (InvalidSignature, KeyError, ValueError) as ex:
            problems.append(f"entry {i}: receipt signature does not verify ({type(ex).__name__})")
        place = position_problem(rd, i, prev)
        if place:
            problems.append(f"entry {i}: {place}")
        prev = e.get("entry_hash", prev)
    gone = head_problem(entries, head)
    if gone:
        problems.append(gone)
    return (not problems, problems)


# ── observation receipts (ADR-0022) ─────────────────────────────────────────

OBSERVATION_DIGEST_PREFIX = "evidence-sha256:"
MAX_EVIDENCE_BYTES = 64 * 1024
_TOKEN = re.compile(r"^[a-z0-9][a-z0-9.-]{0,63}$")            # level, observer
_STATE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")    # recorded state
_INSTANT = re.compile(r"^[0-9T:.+Z-]{10,40}$")                # ISO-8601 instant, no reserved chars


def evidence_digest(evidence: dict) -> str:
    """What an observation receipt signs in place of the evidence: sha256 over canonical JSON
    (sorted keys, no spaces, ASCII). Anyone holding the evidence recomputes it."""
    return OBSERVATION_DIGEST_PREFIX + hashlib.sha256(canonical(evidence).encode("utf-8")).hexdigest()


def observation_matches(receipt_dict: dict, evidence: dict) -> bool:
    """True if this receipt is an observation receipt and `evidence` is what it was signed over.
    Checks content only; the signature and chain are checked by verify_entries / verify_log."""
    basis = receipt_dict.get("basis") or ""
    pairs = dict(p.split("=", 1) for p in basis.split(";") if "=" in p)
    return pairs.get("kind") == "observation" and receipt_dict.get("before") == evidence_digest(evidence)


# ── the signer ───────────────────────────────────────────────────────────────

TICKET_PREFIX = "grafomem-erasure-ticket-v1"


class SignerRefusal(ValueError):
    """The signer observed something that contradicts the claim; it signs nothing (HTTP 409)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _key_claim_basis(after: str) -> str:
    return "caller" if after.startswith("key_destroyed:") else "none"


class LedgerSigner:
    """Holds the receipt key and the log. `sign_receipt` and `complete_erasure` are the only
    ways an entry is born.

    Optional eyes (ADR-0021):
      store — a read-only ThreadStore. With it the signer digests a thread itself before the
              delete (`begin_erasure`) and reads it back after (`complete_erasure`): `before`,
              `scope` and `after` become signer-observed.
      keys  — a SignerKeyStore. With it the signer is the authority for per-thread wrapped
              keys and checks `key_destroyed:<fp>` against its own tombstone: `key` becomes
              signer-observed.
    """

    def __init__(self, private_key, key_id: str, log: ChainedJsonlLog, *,
                 store=None, keys=None, observations: bool = False) -> None:
        self._priv = private_key
        self.key_id = key_id
        self._log = log
        self.store = store
        self.keys = keys
        self.observations = observations
        self._ticket_lock = threading.Lock()
        # a ticket completes once: the used set is rebuilt from the log on start
        self._used_tickets = {e.get("ticket_id") for e in log.entries() if e.get("ticket_id")}

    @classmethod
    def from_seed_hex(cls, seed_hex: str, key_id: str, log: ChainedJsonlLog, **kw) -> "LedgerSigner":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        seed = bytes.fromhex(seed_hex)
        if len(seed) != 32:
            raise ValueError("GRAFOMEM_SIGNER_KEY must be a 32-byte hex seed")
        return cls(Ed25519PrivateKey.from_private_bytes(seed), key_id, log, **kw)

    def public_key_hex(self) -> str:
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        return self._priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()

    def public_key(self):
        return self._priv.public_key()

    def capabilities(self) -> dict:
        return {"store_observed": self.store is not None,
                "store_kind": getattr(self.store, "kind", None),
                "key_authority": self.keys is not None,
                "observations": self.observations,
                "receipt_versions": [1, 2],
                "signs_position": True}

    # -- signing ---------------------------------------------------------------
    def _sign_and_append(self, before: str, after: str, scope: str, basis: dict | None,
                         annotations: dict) -> dict:
        for name, val in (("before", before), ("after", after), ("scope", scope)):
            if not isinstance(val, str) or not val:
                raise ValueError(f"{name} must be a non-empty string")
            if basis is not None and "|" in val:
                raise ValueError(f"{name} must not contain '|'")
        timestamp = datetime.now(timezone.utc).isoformat()

        def build(seq: int, prev: str) -> dict:
            text = None if basis is None else format_basis({**basis, "log_seq": str(seq), "log_prev": prev})
            sig = self._priv.sign(receipt_payload(before, after, scope, self.key_id, timestamp, text))
            rd = {"before": before, "after": after, "scope": scope, "key_id": self.key_id,
                  "timestamp": timestamp, "signature": sig.hex()}
            if text is not None:
                rd["basis"] = text       # inside the signature AND the chain hash
            return rd
        entry = self._log.append_built(build, {"signer": "grafomem-ledger-signer", "recorded_at": timestamp,
                                               **annotations})
        return {"receipt": entry["receipt"], "entry": entry, "public_key": self.public_key_hex()}

    def sign_receipt(self, *, before: str, after: str, scope: str,
                     caller: str | None = None, caller_erased_at: str | None = None,
                     version: int = 1) -> dict:
        """Sign a CALLER'S CLAIM and append. Nothing in it is checked. The timestamp is the
        signer's clock (`recorded_at`); the caller's own erase time travels as an annotation.

        version=2 signs the basis into the receipt — every claim `caller` — so the receipt
        itself says it attests the caller's claim. version=1 is kept for 1.3.0 clients."""
        if version not in (1, 2):
            raise ValueError("version must be 1 or 2")
        basis = None
        if version == 2:
            basis = {"before": "caller", "scope": "caller", "after": "caller", "key": _key_claim_basis(after)}
        return self._sign_and_append(before, after, scope, basis, {
            "caller": caller,
            "caller_erased_at": caller_erased_at,
            "before_basis": "caller_asserted",   # kept for 1.3.0 readers; v2 signs it
        })

    # -- observation receipts (ADR-0022) -----------------------------------------
    def sign_observation(self, *, subject: str, state: str, level: str, evidence: dict,
                         observer: str, observed_at: str | None = None, ref: str | None = None,
                         caller: str | None = None) -> dict:
        """Sign what ANOTHER system observed. Nothing in it is checked against the world: the
        basis says every claim is `caller`, with `kind=observation`, the observer's `level`
        and `observer` name signed in. The receipt maps: scope = subject, before = digest of the
        evidence, after = the state the observer recorded."""
        if not self.observations:
            raise SignerRefusal("observations_off", "this signer does not sign observations "
                                "(GRAFOMEM_SIGNER_OBSERVATIONS)")
        if not isinstance(subject, str) or not subject or len(subject) > 256 or "|" in subject:
            raise ValueError("subject must be a non-empty string without '|', at most 256 characters")
        if not isinstance(state, str) or not _STATE.match(state):
            raise ValueError("state must match " + _STATE.pattern)
        for name, val in (("level", level), ("observer", observer)):
            if not isinstance(val, str) or not _TOKEN.match(val):
                raise ValueError(f"{name} must match " + _TOKEN.pattern)
        if observed_at is not None and (not isinstance(observed_at, str) or not _INSTANT.match(observed_at)):
            raise ValueError("observed_at must be an ISO-8601 instant")
        if not isinstance(evidence, dict) or not evidence:
            raise ValueError("evidence must be a non-empty JSON object")
        if len(canonical(evidence).encode("utf-8")) > MAX_EVIDENCE_BYTES:
            raise ValueError(f"evidence exceeds {MAX_EVIDENCE_BYTES} bytes")
        basis = {"before": "caller", "scope": "caller", "after": "caller", "key": "none",
                 "kind": "observation", "level": level, "observer": observer}
        if observed_at is not None:
            basis["observed_at"] = observed_at
        return self._sign_and_append(evidence_digest(evidence), state, subject, basis, {
            "caller": caller,
            "ref": ref,
        })

    # -- store-observed erasure: begin / complete ---------------------------------
    def _ticket_bytes(self, t: dict) -> bytes:
        return (TICKET_PREFIX + "|" + canonical(t)).encode("utf-8")

    def begin_erasure(self, thread_id: str, caller: str | None = None) -> dict:
        """Read the thread's stored rows ITSELF and return a ticket, signed by this signer,
        binding thread id, digest and read time. Nothing is deleted here and nothing is
        logged; the caller deletes next, then calls complete_erasure with the ticket."""
        if self.store is None:
            raise SignerRefusal("no_store", "this signer has no store handle; use /v1/sign/receipt")
        if not isinstance(thread_id, str) or not thread_id or "|" in thread_id:
            raise ValueError("thread_id must be a non-empty string without '|'")
        digest, counts = self.store.snapshot(thread_id)
        ticket = {"v": 1, "ticket_id": os.urandom(16).hex(), "thread_id": thread_id,
                  "before": digest, "rows": counts,
                  "begun_at": datetime.now(timezone.utc).isoformat(),
                  "key_id": self.key_id, "caller": caller}
        return {"ticket": ticket, "ticket_sig": self._priv.sign(self._ticket_bytes(ticket)).hex()}

    def complete_erasure(self, ticket: dict, ticket_sig: str, after: str, *,
                         caller: str | None = None, caller_erased_at: str | None = None) -> dict:
        """Check what can be checked, then sign. Refuses (SignerRefusal) if the ticket isn't
        this signer's, was already used, the thread still has rows, or a key claim contradicts
        the signer's own key record."""
        from cryptography.exceptions import InvalidSignature
        if self.store is None:
            raise SignerRefusal("no_store", "this signer has no store handle")
        try:
            self._priv.public_key().verify(bytes.fromhex(ticket_sig), self._ticket_bytes(ticket))
        except (InvalidSignature, ValueError, TypeError):
            raise SignerRefusal("bad_ticket", "ticket was not issued by this signer, or was altered")
        thread_id = ticket["thread_id"]
        if not isinstance(after, str) or not after or "|" in after:
            raise ValueError("after must be a non-empty string without '|'")

        with self._ticket_lock:
            if ticket["ticket_id"] in self._used_tickets:
                raise SignerRefusal("ticket_used", "this ticket already produced a receipt")

            # after: read the thread back ourselves
            now_digest, now_counts = self.store.snapshot(thread_id)
            remaining = sum(now_counts.values())
            if remaining:
                raise SignerRefusal("thread_still_present",
                                    f"thread {thread_id!r} still has {remaining} stored rows: {now_counts}")

            # key: check the claim against our own record, if we are the key authority
            key_basis = _key_claim_basis(after)
            key_note = None
            if self.keys is not None:
                rec = self.keys.get(thread_id)
                if after.startswith("key_destroyed:"):
                    fp = after.split(":", 1)[1]
                    if rec is None:
                        raise SignerRefusal("key_unknown", f"no key record for thread {thread_id!r} at this signer")
                    if not rec.get("destroyed"):
                        raise SignerRefusal("key_still_present", f"thread {thread_id!r} key is not destroyed")
                    if rec.get("fp") != fp:
                        raise SignerRefusal("key_fingerprint_mismatch",
                                            f"claimed fp {fp!r}, signer's record {rec.get('fp')!r}")
                    key_basis = "signer"
                elif rec is not None and not rec.get("destroyed"):
                    raise SignerRefusal("key_still_present",
                                        f"thread {thread_id!r} has a live key at this signer but the claim says no key was destroyed")
                elif rec is not None:
                    key_note = "key record already destroyed; claim does not name it"

            basis = {"before": "signer", "scope": "signer", "after": "signer",
                     "key": key_basis, "before_at": ticket["begun_at"]}
            out = self._sign_and_append(ticket["before"], after, thread_id, basis, {
                "caller": caller or ticket.get("caller"),
                "caller_erased_at": caller_erased_at,
                "ticket_id": ticket["ticket_id"],
                "rows_before": ticket.get("rows"),
                "rows_after": now_counts,
                "store_kind": getattr(self.store, "kind", None),
                **({"key_note": key_note} if key_note else {}),
            })
            self._used_tickets.add(ticket["ticket_id"])
            return out

    def entries(self) -> list[dict]:
        return self._log.entries()

    def verify(self) -> tuple[bool, list[str]]:
        return verify_entries(self._log.entries(), self._priv.public_key())


# ── HTTP surface ─────────────────────────────────────────────────────────────

def create_signer_app(signer: LedgerSigner, token: str | None):
    from fastapi import FastAPI, HTTPException, Request
    from pydantic import BaseModel

    if not token and not os.environ.get("UNSAFE_LOCAL_DEV"):
        raise RuntimeError("GRAFOMEM_SIGNER_TOKEN is required (or UNSAFE_LOCAL_DEV=1 for local tests)")

    app = FastAPI(title="GRAFOMEM ledger signer", version="0.2.0", docs_url=None, redoc_url=None)

    def _auth(request: Request) -> None:
        if not token:
            return
        hdr = request.headers.get("authorization", "")
        got = hdr[7:] if hdr.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(got.encode(), token.encode()):
            raise HTTPException(401, "signer: bad or missing bearer token")

    def _refusal(e: SignerRefusal):
        return HTTPException(409, {"code": e.code, "detail": e.detail})

    class SignReceiptRequest(BaseModel):
        before: str
        after: str
        scope: str
        caller: str | None = None
        caller_erased_at: str | None = None
        receipt_version: int = 1

    class BeginRequest(BaseModel):
        thread_id: str
        caller: str | None = None

    class CompleteRequest(BaseModel):
        ticket: dict
        ticket_sig: str
        after: str
        caller: str | None = None
        caller_erased_at: str | None = None

    class ObservationRequest(BaseModel):
        subject: str
        state: str
        level: str
        evidence: dict
        observer: str
        observed_at: str | None = None
        ref: str | None = None
        caller: str | None = None

    class KeyPut(BaseModel):
        wrapped: str
        fp: str

    @app.post("/v1/sign/receipt")
    def sign_receipt(req: SignReceiptRequest, request: Request) -> dict:
        _auth(request)
        try:
            return signer.sign_receipt(before=req.before, after=req.after, scope=req.scope,
                                       caller=req.caller, caller_erased_at=req.caller_erased_at,
                                       version=req.receipt_version)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/v1/sign/erasure/begin")
    def begin(req: BeginRequest, request: Request) -> dict:
        _auth(request)
        try:
            return signer.begin_erasure(req.thread_id, caller=req.caller)
        except SignerRefusal as e:
            raise _refusal(e)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/v1/sign/erasure/complete")
    def complete(req: CompleteRequest, request: Request) -> dict:
        _auth(request)
        try:
            return signer.complete_erasure(req.ticket, req.ticket_sig, req.after,
                                           caller=req.caller, caller_erased_at=req.caller_erased_at)
        except SignerRefusal as e:
            raise _refusal(e)
        except (ValueError, KeyError) as e:
            raise HTTPException(422, str(e))

    @app.post("/v1/sign/observation")
    def sign_observation(req: ObservationRequest, request: Request) -> dict:
        _auth(request)
        if not signer.observations:
            raise HTTPException(404, "this signer does not sign observations")
        try:
            return signer.sign_observation(subject=req.subject, state=req.state, level=req.level,
                                           evidence=req.evidence, observer=req.observer,
                                           observed_at=req.observed_at, ref=req.ref, caller=req.caller)
        except SignerRefusal as e:
            raise _refusal(e)
        except ValueError as e:
            raise HTTPException(422, str(e))

    def _keys():
        if signer.keys is None:
            raise HTTPException(404, "this signer is not a key authority")
        return signer.keys

    @app.get("/v1/keys/{thread_id}")
    def key_get(thread_id: str, request: Request) -> Any:
        _auth(request)
        return {"record": _keys().get(thread_id)}

    @app.put("/v1/keys/{thread_id}")
    def key_put(thread_id: str, body: KeyPut, request: Request) -> Any:
        _auth(request)
        from aml.cloud.signer_stores import KeyRecordConflict
        try:
            return {"record": _keys().put(thread_id, {"wrapped": body.wrapped, "fp": body.fp})}
        except KeyRecordConflict as e:
            raise HTTPException(409, {"code": "key_conflict", "detail": str(e)})

    @app.post("/v1/keys/{thread_id}/tombstone")
    def key_tombstone(thread_id: str, request: Request) -> Any:
        _auth(request)
        return {"fp": _keys().tombstone(thread_id)}

    @app.get("/v1/sign/health")
    def health(request: Request) -> Any:
        _auth(request)
        return {"ok": True, "key_id": signer.key_id, "public_key": signer.public_key_hex(),
                "entries": len(signer.entries()), **signer.capabilities()}

    @app.get("/v1/sign/entries")
    def entries(request: Request) -> Any:
        _auth(request)
        return signer.entries()

    @app.get("/v1/sign/verify")
    def verify(request: Request) -> Any:
        _auth(request)
        ok, problems = signer.verify()
        return {"ok": ok, "problems": problems, "entries": len(signer.entries())}

    return app


def signer_from_env() -> tuple[LedgerSigner, Optional[str]]:
    """Build the signer from GRAFOMEM_SIGNER_KEY / _KEY_ID / _LOG / _TOKEN, plus the optional
    eyes: GRAFOMEM_SIGNER_STORE (postgresql://… read-only role, or sqlite:///path) and
    GRAFOMEM_SIGNER_KEYS (path of the signer's key-authority JSON file), and
    GRAFOMEM_SIGNER_OBSERVATIONS=1 to sign observation receipts (ADR-0022)."""
    seed = os.environ.get("GRAFOMEM_SIGNER_KEY")
    if not seed:
        if os.environ.get("UNSAFE_LOCAL_DEV"):
            seed = os.urandom(32).hex()
        else:
            raise RuntimeError("GRAFOMEM_SIGNER_KEY (32-byte hex seed) is required")
    key_id = os.environ.get("GRAFOMEM_SIGNER_KEY_ID", "grafomem_ledger_signer")
    log = ChainedJsonlLog(os.environ.get("GRAFOMEM_SIGNER_LOG", "grafomem_signer_log.jsonl"))
    from aml.cloud.signer_stores import thread_store_from_url, SignerKeyStore
    store_url = os.environ.get("GRAFOMEM_SIGNER_STORE")
    keys_path = os.environ.get("GRAFOMEM_SIGNER_KEYS")
    return (LedgerSigner.from_seed_hex(seed, key_id, log,
                                       store=thread_store_from_url(store_url) if store_url else None,
                                       keys=SignerKeyStore(keys_path) if keys_path else None,
                                       observations=os.environ.get("GRAFOMEM_SIGNER_OBSERVATIONS") == "1"),
            os.environ.get("GRAFOMEM_SIGNER_TOKEN"))
