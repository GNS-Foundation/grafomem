# openai-agents-grafomem

Wrap the session your [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/) app already
uses, and get a **signed receipt when you erase it**.

```bash
pip install openai-agents-grafomem
```

```python
import asyncio
from agents import Agent, Runner, SQLiteSession
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from openai_agents_grafomem import FileReceiptLog, GrafomemSession, LocalReceiptSigner, verify_log

key = Ed25519PrivateKey.generate()          # in production: load a key you keep
signer = LocalReceiptSigner(key, "my-key-1", FileReceiptLog("receipts.jsonl"))

async def main():
    session = GrafomemSession(SQLiteSession("s-1042", "app.db"), signer=signer)
    await Runner.run(Agent(name="Assistant"), "Hello", session=session)

    receipt = await session.erase()
    assert receipt.verify(key.public_key())

asyncio.run(main())
ok, problems = verify_log(signer.entries(), {"my-key-1": key.public_key()})
```

The four session methods pass through unchanged. **`clear_session()` gives no receipt.** The SDK also
calls it while compacting history, and then writes items back, so a receipt there would be false.

## What `erase()` does

1. Checks that the signer is available. If not, it raises `SignerUnavailable` and deletes nothing.
2. Reads every item, whatever history limit the session has, and computes a SHA-256 digest.
3. Clears the session and reads it back. If items are left, it raises `EraseIncomplete` and signs nothing.
4. Signs the receipt and appends it to the log. If that fails, the items are already gone: the claim is
   saved to `grafomem_receipts_pending.jsonl` (or `pending_path`, or `GRAFOMEM_RECEIPT_PENDING`) and
   `ReceiptPending` is raised. Retry with `PendingReceipts(path).flush(signer)`.

## What a receipt says, and what it doesn't

It says that the items with this digest, in this session, were deleted at this time. Your app says so, and
the receipt records that: `receipt.attests()` returns `caller` for every claim, because no independent
party looked at the database. The receipt is tamper-evident: changing it breaks the signature.

It does not cover:

- **Copies at OpenAI.** By default the SDK sends
  [traces](https://openai.github.io/openai-agents-python/tracing/) there, including inputs and outputs, and
  the Responses API [stores responses](https://developers.openai.com/api/docs/guides/your-data) for 30 days.
- Database backups, replicas and write-ahead logs.
- The same person's other sessions.
- Anything that an agent still running writes after the erase. Stop it first.
- Stored rows that the SDK itself can't decode. They are deleted, but they are not in the digest.

**The session ID stays in the receipt log.** Use an opaque ID, not a name or an email address.

The log's chain hashes are not signed, so someone who can rewrite the file can remove entries. To detect
that, keep the newest entry's `seq` and `entry_hash` elsewhere and pass them as
`verify_log(entries, keys, head=(seq, entry_hash))`.

## Signing outside the app

`RemoteReceiptSigner(url, token)` sends the claim to a separate `grafomem signer` process, which holds the
key and the log. It still takes the app's word for what was deleted. Install that process in its **own
environment**: `grafomem[server]` needs an older `starlette` than `openai-agents` does, so pip can't install both
together.

## Supported stores

| Store | Supported |
| --- | --- |
| `SQLiteSession` | yes |
| `SQLAlchemySession` | on PostgreSQL and SQLite |
| `OpenAIConversationsSession` | no: the data is held by OpenAI |
| others | refused with a `TypeError` until tested |

`EncryptedSession` and `OpenAIResponsesCompactionSession` go outside: wrap the store in `GrafomemSession`, and
pass that to them. Call `erase()` on the `GrafomemSession`. With this wrapper, automatic compaction can't use the
stores' single-transaction replace: it clears and rewrites, or skips when the history it sees is incomplete.

## License

Apache-2.0. © Ulissy s.r.l. · [grafomem.com](https://grafomem.com)
