# Changelog

All notable changes to `langgraph-checkpoint-grafomem` are documented here.

## [Unreleased]

### Fixed
- **Removed or moved log entries (ADR-0023).** The README and the 1.1.0 notes said that dropping or
  reordering an entry is detectable. The chain hashes are not signed, so someone who can rewrite the
  log could recompute them and `verify_log` passed. It now checks the signed place of receipts that
  carry one (from a ledger signer with ADR-0023), and takes an optional `head=(seq, entry_hash)` kept
  from an earlier look. Logs of receipts signed in your own process need `head`.
- **README.** It called the package "Fair Source"; the licence is Apache-2.0. The usage example called
  `receipt.to_json()`, which does not exist; it now uses `receipt_to_dict`.

### Changed
- The package metadata declares the licence as an SPDX expression (`License-Expression: Apache-2.0`).
  Building from source needs `setuptools` ≥ 77.0.3.

## [1.4.0] — 2026-12-23

Requires `grafomem` ≥ 0.7.0 (receipt v2). ADR-0021, from forum #4137 post 16.

### Added
- **Receipts say what they attest.** Every receipt is v2, with a signed `basis` per claim
  (`signer` / `caller` / `none`); `receipt.attests()` reads it. `receipt_to_dict` /
  `receipt_from_dict` carry it. 1.3.0-and-earlier receipts still verify and read as caller-asserted.
- **Store-observed receipts.** When the signer has a read-only store handle (Postgres or SQLite),
  `delete_thread` / `adelete_thread` switch to begin → delete → complete: the `before` digest is
  the signer's own read, and the signer reads the thread back before it signs. No API change for
  callers. New `RemoteReceiptSigner.begin_erasure` / `complete_erasure`, `store_observed`,
  `key_authority`.
- **`RemoteKeyStore`** (opt-in): the signer holds the only stored copy of each wrapped thread key
  and checks `key_destroyed:<fp>` itself. `KeyStoreConflict`; `ThreadKeyManager` falls back to the
  authority's record if another process created the key first.
- **`SignerRefused`** (subclass of `SignerUnavailable`): the signer was reachable but its own
  observation contradicted the claim. After the delete it leaves the erasure pending, with the
  ticket, and nothing is signed.

### Changed
- `LocalReceiptSigner` and the caller-claim path sign v2 receipts with every claim `caller`.
- Pending markers keep the signer's ticket; `flush_pending()` completes with it.

## [1.3.0] — 2026-11-13

### Added
- **Separate receipt signer (opt-in).** `receipt_signer=RemoteReceiptSigner(url, token)` makes
  the saver hand erasure claims to a `grafomem signer` process that holds the receipt key and
  the only write handle to the log; the saver holds neither. Receipts carry the signer's
  `key_id`; `verify_log` / `Receipt.verify` work unchanged. Fail closed: `delete_thread`
  pre-flights the signer and refuses (`SignerUnavailable`) if it is down; a failure after the
  delete leaves a pending marker (`ReceiptPending`, `flush_pending()`, `pending()`), or
  continues with `allow_unreceipted=True`. New exports: `ReceiptSigner`, `LocalReceiptSigner`,
  `RemoteReceiptSigner`, `ReceiptPending`, `SignerUnavailable`. (ADR-0020, C4 from the forum
  thread.)

### Changed
- The same-process behaviour is now the named `LocalReceiptSigner` (still the default). Passing
  both `receipt_log` and `receipt_signer` raises. `saver.audit_log()` reads through the signer.

## [1.2.1] — 2026-11-03

### Fixed
- Renamed a test fixture marker (`{"secret": "..."}` → `{"note": "..."}`) that tripped a
  secret-scanner false positive (gitleaks `generic-api-key`). No functional or API change; the
  published code is identical in behavior.

## [1.2.0] — 2026-11-03

### Added
- **Per-thread crypto-erasure (opt-in).** Pass a `ThreadKeyManager` to `GrafomemSerializer` and
  each thread's checkpoint payloads are encrypted under a per-thread Data Encryption Key (DEK),
  wrapped under a master KEK (`GRAFOMEM_MASTER_KEY`). `delete_thread` destroys the thread's DEK,
  so residual ciphertext outside the wrapper — SQLite freelist/WAL, Postgres dead tuples,
  replicas, snapshots, backups — becomes undecryptable. The erasure receipt's `after` field then
  carries `key_destroyed:<fingerprint>`, so the signed receipt commits to the key destruction.
  Keys live in a pluggable `KeyStore` (default `FileKeyStore` at `GRAFOMEM_THREAD_KEYS` or
  `grafomem_thread_keys.json`; `InMemoryKeyStore` for tests). New exports: `ThreadKeyManager`,
  `KeyStore`, `FileKeyStore`, `InMemoryKeyStore`, `ThreadKeyDestroyed`, `ThreadContextMissing`.

### Changed
- **Opt-in and backward compatible.** Without a `ThreadKeyManager`, behavior is unchanged
  (signed, not encrypted; `after="erased"`), and checkpoints written by 1.0/1.1 still load. The
  content hash is computed over plaintext, so the receipt's content binding is unchanged by
  encryption.

### Known limitation
- With encryption on, a **cross-thread `list()`** (no `thread_id` in scope) raises
  `ThreadContextMissing` — list per thread. This is deliberate: one decryption context cannot
  span threads with per-thread keys.

### Scope (unchanged honesty)
- Key-destruction crypto-erasure, not a guarantee the physical ciphertext bytes were overwritten.
  Assumes the KEK and key store are managed correctly; losing the KEK makes threads unrecoverable.
- Encryption stays inside the adapter (the signed `.gfm` blob); the core `grafomem` CSO wire
  format is unchanged. See ADR 0015.

## [1.1.0] — 2026-11-03

### Added
- **Append-only, hash-chained erasure log.** Every `delete_thread` / `adelete_thread`
  now appends a chained entry to a durable `ReceiptLog`. Each entry links to the previous
  by hash, so reordering or silently dropping an entry is detectable, and the receipt
  signature inside each entry catches forgery. A thread that was never deleted has no
  entry — so an auditor can distinguish a real deletion from a `delete_thread` that was
  never called. `FileReceiptLog` (JSONL) persists across process restarts;
  `InMemoryReceiptLog` is available for tests. `verify_log(entries, trusted_keys)` checks
  the chain and every signature end to end. New `GrafomemCheckpointSaver.audit_log()`.

### Changed (behavior — read before upgrading)
- **The erasure receipt now binds the thread's content.** The signed `before` field is a
  SHA-256 digest of the thread's entire checkpoint history as it stood immediately before
  deletion (previously the literal string `"thread_data"`). The receipt now commits to the
  specific data that was erased, verifiable with the public key and no database access. A
  thread with no checkpoints yields the sentinel `EMPTY_THREAD_DIGEST`. Code that asserted
  `receipt.before == "thread_data"` must be updated; `receipt.verify(public_key)` is
  unchanged.
- **Default erasure log file.** When no `receipt_log` is passed, the saver writes the log
  to `grafomem_receipts.jsonl` in the working directory (override with the
  `GRAFOMEM_RECEIPT_LOG` env var, or pass a `ReceiptLog`). The file is created on the first
  erasure, not at construction. Pass `InMemoryReceiptLog()` to opt out of disk entirely.

### Still out of scope (stated plainly)
- The receipt is tamper-evidence and non-repudiation for the erase transition, bound to a
  key and timestamp — **not** a claim of media-level unrecoverability. The inner store's
  WAL, dead tuples, replicas, snapshots and backups are outside this wrapper's control.
  Per-thread crypto-erasure (a per-thread key destroyed on delete, with the receipt
  committing to key destruction) is the planned next step to cover residual copies.

## [1.0.1]
- Published on PyPI. (Packaging/patch release.)

## [1.0.0]
- Initial release: `GrafomemSerializer` (Ed25519-signed `.gfm` checkpoints, verified on
  load) and `GrafomemCheckpointSaver` (wraps an existing saver; emits a signed erasure
  receipt on `delete_thread`).
