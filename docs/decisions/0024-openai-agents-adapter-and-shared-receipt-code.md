# 0024 — OpenAI Agents SDK adapter, and receipt code shared from core

**Status:** accepted 2027-01-01 (design approved by Camilo before the build) · **Relates to:**
[0015](0015-checkpointer-crypto-erasure-stays-adapter-local.md),
[0020](0020-erasure-signer-is-not-the-caller.md), [0021](0021-receipts-say-what-the-signer-observed.md),
[0023](0023-receipts-sign-their-place-in-the-log.md).

## Problem

Erasure receipts exist for LangGraph only. The OpenAI Agents SDK keeps history in a small `Session` interface
with the same need. The receipt log and signers sit inside `langgraph-checkpoint-grafomem`, so a second
adapter would have to install LangGraph code or copy them.

## Decision

1. **A separate package, `openai-agents-grafomem`**, with one class, `GrafomemSession`. It wraps an existing
   session and adds `erase()`.
2. **`clear_session()` never gives a receipt.** In openai-agents 0.30.0 the SDK's compaction calls it and then
   writes items back. A receipt there would be false.
3. **The log and signers move to core**: `grafomem.receipt_log` and `grafomem.receipt_signer`, MIT. The LangGraph
   package keeps its copy until its next release; a test checks that each verifies the other's logs. The
   store-observed path and `RemoteKeyStore` stay there, because they are about LangGraph's tables and keys.
4. **The core log locks its file and reads the tail on every append.** A LangGraph app has one saver. A session
   object is made per conversation, often in several workers, and a cached tail would fork the chain.
5. **Exact store types only**: `SQLiteSession`, and `SQLAlchemySession` on PostgreSQL or SQLite. A store that hides
   items from `get_items()` would give a digest that leaves them out.
6. **No per-session encryption in version 1.** Backups are therefore not covered, and the README says so.

## Consequences

- Every claim in these receipts is `caller`. The ledger signer reads LangGraph tables only.
- `grafomem[server]` (starlette < 1.2) and `openai-agents` (starlette ≥ 1.3.1) can't be installed together. A ledger
  signer needs its own environment, and CI tests the two in separate jobs.
- The receipt code exists twice until the LangGraph package imports it from core.
- **Stop rule:** if nobody outside Ulissy uses the adapter within 90 days of its release, no further SDK adapter
  (Google ADK) is started. Downloads alone don't count.
