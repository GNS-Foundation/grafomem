# 0021 — Receipts say what the signer observed, and the signer observes the store

**Status:** built 2026-12-12 (grafomem 0.7.0, langgraph-checkpoint-grafomem 1.4.0), pending the
operator's review. · **Relates to:** [0015](0015-checkpointer-crypto-erasure-stays-adapter-local.md),
[0016](0016-erasure-certificates-are-factual.md), [0020](0020-erasure-signer-is-not-the-caller.md).
Trigger: forum.langchain.com #4137, post 16 — the fifth criterion, after C1 (content-bound), C2
(chained, append-only), C3 (key destroyed) and C4 (signer ≠ caller): **C5, the signer checks the claim.**

## Question

0020 moved the receipt key and the only log write handle out of the saver. But in 1.3.0 / 0.6.0 the
saver still hands the signer the whole claim — `before` digest, `scope` (thread id), `after` — and the
signer checks none of it. "A buggy or compromised saver can still get a validly signed receipt for the
wrong thread, or for a digest it made up." Correct. Worse: the `before_basis: caller_asserted` note
the signer wrote was an entry annotation, outside the signed payload and the chain hash, so a receipt
read on its own did not say it.

## Decision

### A. The receipt says what it attests (core `Receipt` v2)

`grafomem.runtime.Receipt` gains an optional `basis`. When present, the signed payload is
`grafomem-receipt-v2|before|after|scope|key_id|timestamp|basis`, where `basis` is the canonical
`k=v;…` text of `{before, scope, after, key} ∈ {signer, caller, none}` plus an optional `before_at`.
Stripping or editing the basis breaks the signature. A v1 receipt (no basis) verifies as before and
`attests()` reads it as `caller` on every claim. Every new receipt is v2:

- `LocalReceiptSigner` and the signer's claim endpoint (`receipt_version: 2`) sign every claim as
  `caller`. The claim endpoint still returns v1 to clients that don't ask for v2, so 1.3.0 adapters
  keep working against a 0.7.0 signer.

### B. The signer observes the store (read-only), in two steps

`LedgerSigner(store=ThreadStore)`: `PostgresThreadStore` (LangGraph `PostgresSaver` tables; a role
with SELECT only; reads in one `REPEATABLE READ, READ ONLY` transaction) or `SqliteThreadStore`
(`SqliteSaver` tables; file opened `mode=ro`). Configured by `GRAFOMEM_SIGNER_STORE`.

1. `POST /v1/sign/erasure/begin {thread_id}` — the signer digests the thread's stored rows itself
   (`store-sha256:` over sorted `table|sha256(row)`; rows as stored, so no decryption key is needed)
   and returns a ticket **it signed** (`grafomem-erasure-ticket-v1|canonical(ticket)`), binding thread
   id, digest, row counts and read time. Stateless: nothing is logged at begin.
2. The caller deletes and destroys the key.
3. `POST /v1/sign/erasure/complete {ticket, ticket_sig, after}` — the signer verifies its own ticket
   signature, refuses a ticket already used (the used set is rebuilt from the log on start), reads the
   thread back and refuses unless zero rows remain, then signs with `before=signer, scope=signer,
   after=signer` and `before_at` = the begin read time. 409 refusals carry a code:
   `bad_ticket`, `ticket_used`, `thread_still_present`, `key_*`, `no_store`.

The adapter switches automatically when the signer's health says `store_observed`. Fail closed is
unchanged and extended: a failed begin deletes nothing; a failure or refusal at complete leaves a
pending marker **with the ticket**, so `flush_pending()` completes against the signer's original read.

### C. The signer as key authority (opt-in, 0020 F3)

`LedgerSigner(keys=SignerKeyStore)` (`GRAFOMEM_SIGNER_KEYS`) and the adapter's `RemoteKeyStore`: the
only stored copy of each wrapped per-thread DEK lives at the signer; a key is created once and a
destroyed key is never recreated. At complete, a `key_destroyed:<fp>` claim must match a tombstone with
that fingerprint in the signer's own record (else `key_unknown`, `key_still_present`,
`key_fingerprint_mismatch`); a claim of no key while the signer holds a live one is refused. Then
`key=signer`. Off by default: one signer round trip per thread per process on first use.

## What C5 buys, stated once

*With a store-observing signer, a receipt's `before` digest is the signer's own read of the store, its
thread id is the thread the signer read, and "erased" is the signer's own read-back — and the receipt
says so inside its signature. A buggy or compromised saver cannot get a receipt for a digest it made up
or for a thread it didn't delete.* Still tamper-evident, never tamper-proof.

## Limits (stated in the README too)

- Rows written between begin and the delete are deleted but not digested: a receipt can understate,
  never overstate. Closing that needs the signer to perform the delete (write access); not chosen.
- Read-only is enforced by the role / file mode the operator grants; the READ ONLY session is a second
  guard, not a proof. A saver writing to a different store than the signer reads would get an empty
  digest — visible in the receipt, not detected.
- `key=signer` means the signer's authoritative copy is destroyed; the live DEK was in the saver's memory.
- Stores no other process can read (`InMemorySaver`) stay on the claim path, labelled `caller`.
- A compromised **signer** can still lie; its key, host and store role are what remain to be trusted.
- The Cloud API is not yet a client of the signer (0020 part 2): certificates issued by the API still
  run the 0016 probe in the caller's process. Unchanged by this record.

## Consequences

- Adapter `tests/test_store_observed_signer.py` (SQLite and Postgres, real HTTP signer) and core
  `tests/test_ledger_signer.py`. Each refusal was checked to fail when its guard is removed.
- grafomem 0.7.0 (new endpoints, receipt v2, optional env); langgraph-checkpoint-grafomem 1.4.0
  (requires grafomem ≥ 0.7.0 for `Receipt` v2).
