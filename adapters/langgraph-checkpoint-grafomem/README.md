# langgraph-checkpoint-grafomem

A drop-in LangGraph checkpointer that wraps the saver you already use and adds two things:

- **every checkpoint is Ed25519-signed** (tamper-evident — a modified checkpoint fails verification on load), and
- **`delete_thread` emits a signed erasure receipt**, appended to an append-only, hash-chained log.

It's licensed under **Apache-2.0**: free to self-host and modify, your own signing keys, no cloud dependency.

```bash
pip install langgraph-checkpoint-grafomem
```

## Usage

It wraps your existing saver; nothing else about how you build changes.

```python
import json
import sqlite3
from langgraph.checkpoint.sqlite import SqliteSaver
from grafomem_checkpoint import GrafomemSerializer, GrafomemCheckpointSaver, receipt_to_dict

conn = sqlite3.connect("memory.db", check_same_thread=False)
inner = SqliteSaver(conn, serde=GrafomemSerializer(private_key, key_id=key_id, trusted_keys=trusted_keys))
saver = GrafomemCheckpointSaver(inner)
graph = builder.compile(checkpointer=saver)

# right to be forgotten, with proof:
saver.delete_thread("user-123")
receipt = saver.last_receipt("user-123")
assert receipt.verify(public_key)   # signed proof of the erasure transition
print(json.dumps(receipt_to_dict(receipt), indent=2))
```

## The erasure receipt

On `delete_thread`, the receipt's signed `before` field is a **SHA-256 digest of the thread's
entire checkpoint history as it stood immediately before deletion** — so it commits to the
specific data that was erased, not merely to the fact that an erase happened. Anyone with the
public key can verify it, no database access required.

## The append-only erasure log

Every erasure is appended to a hash-chained `ReceiptLog`. The signature inside each entry catches
forgery and edits. A thread that was never deleted simply has no entry — so **an auditor can
distinguish a real deletion from a `delete_thread` that was never called**, as long as no entry was
removed:

- The chain hashes are not signed. Someone who can rewrite the file can remove or move an entry and
  recompute them.
- Receipts from a GRAFOMEM ledger signer that signs positions (ADR-0023) show this, except when the
  last entries were removed. Receipts signed inside your own process don't.
- To cover both cases, keep the newest entry's `seq` and `entry_hash` somewhere the log's operator
  can't change, and pass them later as `verify_log(entries, keys, head=(seq, entry_hash))`.

```python
from grafomem_checkpoint import FileReceiptLog, verify_log

saver = GrafomemCheckpointSaver(inner, receipt_log=FileReceiptLog("receipts.jsonl"))
# ... delete some threads ...

entries = saver.audit_log()                 # all erasures, in append order, survives restart
ok, problems = verify_log(entries, {key_id: public_key})
assert ok, problems
```

The default log is a `FileReceiptLog` at `grafomem_receipts.jsonl` (override with the
`GRAFOMEM_RECEIPT_LOG` env var, or pass your own `ReceiptLog`). The file is created on the first
erasure. Pass `InMemoryReceiptLog()` to opt out of disk entirely.

## Per-thread crypto-erasure (opt-in)

The receipt and log above prove an erasure *happened*, but the inner store's residual copies
(WAL, dead tuples, replicas, backups) are outside the wrapper. To cover those, turn on per-thread
encryption: each thread's checkpoints are encrypted under a per-thread key, and `delete_thread`
**destroys that key** — so residual ciphertext becomes undecryptable, and the receipt commits to
the key destruction.

```python
from grafomem_checkpoint import GrafomemSerializer, GrafomemCheckpointSaver, ThreadKeyManager

# master key (KEK) wraps the per-thread keys; keep it safe, losing it makes threads unrecoverable
km = ThreadKeyManager()  # reads GRAFOMEM_MASTER_KEY (32-byte hex); keys in GRAFOMEM_THREAD_KEYS
serde = GrafomemSerializer(private_key, key_id=key_id, trusted_keys=trusted_keys, key_manager=km)
inner = SqliteSaver(conn, serde=serde)
saver = GrafomemCheckpointSaver(inner)

saver.delete_thread("user-123")
receipt = saver.last_receipt("user-123")
assert receipt.after.startswith("key_destroyed:")   # signed commitment to the destroyed key
```

Encryption is opt-in (no `key_manager` → unchanged signed-but-plaintext behavior), backward
compatible (1.0/1.1 checkpoints still load), and stays inside the adapter — the core `.gfm` wire
format is untouched. One constraint: with encryption on, a cross-thread `list()` raises
`ThreadContextMissing`; list per `thread_id`.

## Separate signer (opt-in, 1.3.0)

By default the saver signs receipts with the same key that signs checkpoints, and appends to a
log file it opens itself — so a buggy or compromised process can sign a receipt that verifies.
To take both the key and the log out of the agent's hands, run a **ledger signer** as a separate
process and point the saver at it:

```bash
# the signer: holds the receipt key and the only write handle to the log
GRAFOMEM_SIGNER_KEY=$(python -c "import secrets;print(secrets.token_hex(32))") \
GRAFOMEM_SIGNER_TOKEN=... grafomem signer --port 8644 --log receipts.jsonl
```

```python
from grafomem_checkpoint import RemoteReceiptSigner

saver = GrafomemCheckpointSaver(
    inner, receipt_signer=RemoteReceiptSigner("http://127.0.0.1:8644", token="..."))
```

The saver then holds **no receipt key and no log handle**: it hands the signer a claim
(`before`, `after`, `thread_id`), the signer signs with its own key and appends. Receipts carry
the signer's `key_id`; `verify_log` and `Receipt.verify` work unchanged against the signer's
public key, which the saver learns at start-up. Entries record the caller and mark the `before`
digest as **caller-asserted** — the signer cannot look inside your store, so what this buys is
custody separation, not independent verification of the claim.

Failure semantics are **fail closed**: `delete_thread` checks the signer *before* deleting and
refuses (`SignerUnavailable`) if it is down. If the signer fails between the delete and the sign,
the thread is erased and unreceipted: a marker goes to `grafomem_receipts_pending.jsonl`
(`GRAFOMEM_RECEIPT_PENDING`) and `ReceiptPending` is raised; `saver.flush_pending()` retries, and
the eventual entry shows `caller_erased_at` earlier than `recorded_at`. Pass
`allow_unreceipted=True` to record the marker and continue instead of raising. The old
behaviour is `LocalReceiptSigner` and remains the default.

## What a receipt attests (1.4.0)

Every receipt now carries a signed `basis`: for each claim, who established it. `signer` means
the signing process observed it itself; `caller` means the process that asked for the receipt
said so and nothing checked it; `none` means the receipt makes no such claim.

```python
r = saver.last_receipt("t1")
r.attests()   # {'before': 'signer', 'scope': 'signer', 'after': 'signer', 'key': 'signer', 'before_at': '…'}
```

The basis is inside the signature (receipt v2: `grafomem-receipt-v2|before|after|scope|key_id|timestamp|basis`),
so stripping or editing it breaks verification. Receipts from 1.3.0 and earlier (v1, no basis)
still verify and read as `caller` on every claim, because no signer checked them.

| Setup | before | scope | after | key |
| --- | --- | --- | --- | --- |
| `LocalReceiptSigner` (default) | caller | caller | caller | caller / none |
| `RemoteReceiptSigner`, signer without a store handle | caller | caller | caller | caller / none |
| `RemoteReceiptSigner`, signer with a read-only store handle | signer | signer | signer | caller / none |
| … and `RemoteKeyStore` (signer is the key authority) | signer | signer | signer | signer |

### Store-observed receipts (Postgres, SQLite)

Give the signer its own **read-only** view of the checkpoint store and it stops taking the
caller's word for the thread:

```bash
# Postgres: a role with SELECT on checkpoints, checkpoint_blobs, checkpoint_writes and nothing else
GRAFOMEM_SIGNER_STORE=postgresql://signer_ro:...@db/app \
# SQLite: the signer must be able to read the file; it is opened mode=ro
# GRAFOMEM_SIGNER_STORE=sqlite:////var/lib/app/checkpoints.sqlite \
GRAFOMEM_SIGNER_KEY=... GRAFOMEM_SIGNER_TOKEN=... grafomem signer --port 8644 --log receipts.jsonl
```

The saver needs no change: it sees `store_observed` at start-up and switches to a two-step erasure.

1. **begin** (before anything is deleted): the signer reads every stored row of the thread itself,
   in one snapshot, and digests them as stored (ciphertext included, so no key is needed). It
   returns a ticket it signed, binding the thread id, that digest and the read time.
2. The saver deletes the thread and destroys its key, as before.
3. **complete**: the signer reads the thread back and signs only if no rows are left. The digest
   in the receipt is the signer's, from step 1; the caller never supplies one.

What this refuses: a made-up digest (there is no way to hand one in; an edited ticket fails the
signer's signature), the wrong thread (deleting Y and asking for a receipt on X fails, because X
still has rows), a partial delete, and a second receipt from the same ticket. A refusal after the
delete leaves the erasure pending (`ReceiptPending`, with the ticket kept for `flush_pending()`),
and nothing is signed. If the signer can't read the store at begin, nothing is deleted.

Limits: rows written to the thread between begin and the delete are deleted but not in the digest,
so a receipt can understate what was deleted, never overstate it. The signer sees the store it is
pointed at; read-only is enforced by the role or file mode you give it (the session is also put in
read-only mode as a second guard). `InMemorySaver` and other stores another process can't read stay
on the caller-claim path, and their receipts say so.

### The signer as key authority (opt-in)

With crypto-erasure on, the `after` claim `key_destroyed:<fp>` is still the caller's word unless
the signer owns the keys. `RemoteKeyStore` puts the only stored copy of each wrapped per-thread key
at the signer (`GRAFOMEM_SIGNER_KEYS=/path/keys.json`), and the tombstone is written there:

```python
from grafomem_checkpoint import RemoteKeyStore, ThreadKeyManager

km = ThreadKeyManager(master_key_hex, key_store=RemoteKeyStore("http://127.0.0.1:8644", token="..."))
```

At complete the signer checks the claim against its own record: the key must be tombstoned and
the fingerprint must match, or it refuses. A destroyed key is never recreated. Cost: one signer
round trip per thread per process the first time the thread's key is needed. Limit: while a thread
is live its key is in the saver's memory, so `key=signer` means the signer's authoritative copy is
destroyed, not that no copy can exist anywhere.

## What it proves — and what it doesn't

The receipt is **tamper-evidence and non-repudiation for the erase transition**, bound to a key
and a timestamp, with the thread's pre-deletion content bound in. The honest statement is *"we can
prove this thread was erased on this date, bound to what was there, signed and independently
verifiable."*

On its own it is **not** a claim of media-level unrecoverability: the inner store's WAL, freelist
pages, dead tuples before VACUUM, replicas, snapshots and backups are outside this wrapper's
control. Turning on per-thread crypto-erasure (above) covers those residual copies by destroying
the thread's key on delete — but that is still key-destruction, not a guarantee the physical
ciphertext bytes were overwritten, and it depends on the KEK and key store being managed correctly.

## License

Apache-2.0. © Ulissy s.r.l. · [grafomem.com](https://grafomem.com)
