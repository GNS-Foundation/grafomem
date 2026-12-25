# 0023 — Receipts sign their place in the log

**Status:** proposed 2026-12-25, built on the branch that introduces this record, pending the operator's
review. · **Relates to:** [0017](0017-hash-chained-erasure-ledger-and-mcp-erasure-service.md),
[0020](0020-erasure-signer-is-not-the-caller.md), [0021](0021-receipts-say-what-the-signer-observed.md),
[0022](0022-observation-receipts.md). Trigger: preparing the tampering test of
`research/withdrawn-lesson`, before any of its main runs.

## Problem

Each entry holds a signed receipt and two chain hashes, `prev_entry_hash` and `entry_hash`. The signature
covers the receipt only. The hashes are plain SHA-256 over public data, so anyone who can write the exported
log can remove or move an entry and recompute every later hash. No key is needed. `verify_entries` and the
adapter's `verify_log` then accept the log.

The chain therefore caught only an editor who did not recompute it. The adapter's README, its 1.1.0 notes and
the signer's module text said more than that.

## Decision

1. **The signer signs the place.** Every v2 receipt from `LedgerSigner` carries two more pairs in its signed
   basis: `log_seq`, its position, and `log_prev`, the hash of the entry before it. The receipt is built while
   the log is locked, so no other entry can take that place. The receipt format is still v2: a basis may hold
   extra pairs, and older verifiers ignore them.
2. **Both verifiers check it.** An entry that signs a place must be found there. `log_prev` covers everything
   before it, so it also protects older entries that sign no place.
3. **Both verifiers accept a kept head.** `head=(seq, entry_hash)`, kept from an earlier look at the log, shows
   removed trailing entries. It also protects logs whose receipts sign no place.
4. **The texts say what is covered.** README, change logs and module texts are corrected.

## What stays open

- **Removed trailing entries** leave a valid shorter log. Only a kept head shows them, and nothing publishes one
  automatically.
- **Receipts signed in the caller's own process** (`LocalReceiptSigner`) and **v1 receipts** sign no place. They
  need a kept head.
- **Whoever holds the signing key** can write a new log from the start.
- **The server's erasure ledger** (0017) uses the same unsigned chain. Someone who can rewrite its table can also
  recompute it. It is not changed here.

## Compatibility

Existing logs verify as before. A log may mix entries with and without a signed place. Code that compares the
whole basis text of a v2 receipt must allow the two new pairs. `Receipt.attests()` leaves them out, so its
result does not change; `grafomem` 0.7.0 does not have that filter and shows them.
