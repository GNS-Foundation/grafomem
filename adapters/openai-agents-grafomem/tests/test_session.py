import asyncio
import json
import os
import sqlite3
import types
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agents import Agent, ModelResponse, Runner, SQLiteSession, Usage
from agents.extensions.memory import AdvancedSQLiteSession, EncryptedSession, SQLAlchemySession
from agents.memory import OpenAIConversationsSession, OpenAIResponsesCompactionSession, SessionSettings
from agents.models.interface import Model
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

from grafomem.receipt_log import receipt_from_dict
from openai_agents_grafomem import (
    EraseIncomplete, FileReceiptLog, GrafomemSession, LocalReceiptSigner, PendingReceipts,
    ReceiptPending, SignerUnavailable, items_digest, verify_log,
)

PG = os.environ.get("GRAFOMEM_TEST_PG_DSN")
KEY_ID = "test-key"


def msg(text):
    return {"role": "user", "content": text}


@pytest.fixture
def signer(tmp_path):
    return LocalReceiptSigner(Ed25519PrivateKey.generate(), KEY_ID, FileReceiptLog(str(tmp_path / "r.jsonl")))


@pytest.fixture(params=["sqlite", "sqlalchemy-sqlite", "sqlalchemy-postgres"])
def store(request, tmp_path):
    """Returns make(session_id=None, settings=None) -> inner session on one shared database."""
    if request.param == "sqlalchemy-postgres" and not PG:
        pytest.skip("GRAFOMEM_TEST_PG_DSN not set")
    default = f"s-{uuid.uuid4().hex}"

    def make(session_id=None, settings=None):
        sid = session_id or default
        if request.param == "sqlite":
            return SQLiteSession(sid, str(tmp_path / "a.db"), session_settings=settings)
        url = (f"sqlite+aiosqlite:///{tmp_path}/b.db" if request.param == "sqlalchemy-sqlite"
               else PG.replace("postgresql://", "postgresql+asyncpg://", 1))
        return SQLAlchemySession.from_url(sid, url=url, create_tables=True, session_settings=settings)
    return make


@pytest.fixture
def wrap(signer, tmp_path):
    return lambda inner, s=None: GrafomemSession(inner, signer=s or signer, pending_path=str(tmp_path / "p.jsonl"))


class EchoModel(Model):
    """Answers without a network call and records what it was sent."""
    def __init__(self):
        self.inputs = []

    async def get_response(self, system_instructions, input, *args, **kwargs):
        self.inputs.append(list(input))
        return ModelResponse(output=[ResponseOutputMessage(
            id="m", type="message", role="assistant", status="completed",
            content=[ResponseOutputText(type="output_text", text="ok", annotations=[])])],
            usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError


class FakeCompactClient:
    class responses:
        @staticmethod
        async def compact(**kwargs):
            return types.SimpleNamespace(output=[msg("summary")], usage=None, id="r")


def test_runner_then_erase(store, wrap, signer):
    async def go():
        s, other, model = wrap(store()), wrap(store(f"other-{uuid.uuid4().hex}")), EchoModel()
        await other.add_items([msg("keep me")])
        agent = Agent(name="a", model=model)
        await Runner.run(agent, "one", session=s)
        await Runner.run(agent, "two", session=s)
        assert len(model.inputs[1]) == 3          # the second turn saw the first
        stored = await s.get_items()

        r = await s.erase()
        assert r.before == items_digest(stored)
        assert (r.after, r.scope) == ("erased", s.session_id)
        assert r.verify(signer.public_key())
        assert r.attests() == {"before": "caller", "scope": "caller", "after": "caller", "key": "none"}
        assert await store().get_items() == []    # read by an independent session object
        assert await other.get_items() == [msg("keep me")]
        assert verify_log(signer.entries(), {KEY_ID: signer.public_key()}) == (True, [])
        await other.erase()
    asyncio.run(go())


def test_compaction_gives_no_receipt(store, wrap, signer):
    async def go():
        s = wrap(store())
        await s.add_items([msg(str(i)) for i in range(4)])
        c = OpenAIResponsesCompactionSession(s.session_id, s, client=FakeCompactClient(), compaction_mode="input")
        await c.run_compaction({"force": True})
        assert await s.get_items() == [msg("summary")]
        assert signer.entries() == []
        await s.clear_session()
        assert signer.entries() == []
    asyncio.run(go())


def test_history_limit_does_not_shorten_the_digest(store, wrap):
    async def go():
        items = [msg(str(i)) for i in range(5)]
        s = wrap(store(settings=SessionSettings(limit=2)))
        await s.add_items(items)
        assert len(await s.get_items()) == 2
        assert (await s.erase()).before == items_digest(items)
    asyncio.run(go())


def test_failed_or_partial_delete_is_never_signed(store, wrap, signer, monkeypatch):
    async def go():
        s = wrap(store())
        await s.add_items([msg("a")])

        async def nothing(): ...
        async def fails(): raise OSError("disk")
        real = s.inner.clear_session
        monkeypatch.setattr(s.inner, "clear_session", nothing)
        with pytest.raises(EraseIncomplete):
            await s.erase()
        monkeypatch.setattr(s.inner, "clear_session", fails)
        with pytest.raises(OSError):
            await s.erase()
        assert signer.entries() == [] and s._pending.items() == []
        monkeypatch.setattr(s.inner, "clear_session", real)
        await s.erase()
    asyncio.run(go())


def test_altered_receipt_and_log_fail(store, wrap, signer):
    async def go():
        s = wrap(store())
        await s.add_items([msg("a")])
        await s.erase()
    asyncio.run(go())
    keys = {KEY_ID: signer.public_key()}
    for field, value in [("before", "items-sha256:00"), ("scope", "someone-else"),
                         ("timestamp", "2020-01-01T00:00:00+00:00"), ("basis", None)]:
        entries = json.loads(json.dumps(signer.entries()))
        entries[0]["receipt"][field] = value
        assert not receipt_from_dict(entries[0]["receipt"]).verify(signer.public_key())
        assert not verify_log(entries, keys)[0]


def test_signer_down_deletes_nothing(store, wrap, signer, monkeypatch):
    async def go():
        s = wrap(store())
        await s.add_items([msg("a")])

        def down(): raise SignerUnavailable("down")
        with monkeypatch.context() as m:
            m.setattr(signer, "preflight", down)
            with pytest.raises(SignerUnavailable):
                await s.erase()
        assert await s.get_items() == [msg("a")]
        await s.erase()
    asyncio.run(go())


@pytest.mark.parametrize("error", [SignerUnavailable("down"), OSError("disk full")])
def test_signing_failure_is_pending_and_retried(store, wrap, signer, monkeypatch, error):
    async def go():
        s = wrap(store())
        await s.add_items([msg("a")])

        def fails(*a, **k): raise error
        with monkeypatch.context() as m:
            m.setattr(signer, "sign_and_record", fails)
            with pytest.raises(ReceiptPending) as e:
                await s.erase()
        assert await s.get_items() == [] and signer.entries() == []
        pending = PendingReceipts(e.value.marker_path)
        assert pending.flush(signer) == 1 and pending.items() == []
        assert signer.entries()[0]["receipt"]["before"] == items_digest([msg("a")])
    asyncio.run(go())


def test_cancelled_erase_still_leaves_a_receipt(wrap, signer, tmp_path, monkeypatch):
    async def go():
        s = wrap(SQLiteSession("s", str(tmp_path / "c.db")))
        await s.add_items([msg("a")])
        cleared, real = asyncio.Event(), s.inner.clear_session

        async def slow():
            await real()
            cleared.set()
            await asyncio.sleep(0.05)
        monkeypatch.setattr(s.inner, "clear_session", slow)
        t = asyncio.create_task(s.erase())
        await cleared.wait()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        assert len(signer.entries()) == 1
    asyncio.run(go())


def test_under_encrypted_session(wrap, tmp_path):
    """EncryptedSession goes outside; the digest covers the stored, encrypted items, and expired
    ones that EncryptedSession would skip."""
    async def go():
        s = wrap(SQLiteSession("s", str(tmp_path / "e.db")))
        enc = EncryptedSession("s", s, encryption_key="k" * 44, ttl=1)
        await enc.add_items([msg("secret")])
        stored = await s.get_items()
        assert "secret" not in json.dumps(stored)
        await asyncio.sleep(2.1)
        assert await enc.get_items() == []
        assert (await s.erase()).before == items_digest(stored)
    asyncio.run(go())


def test_sqlite_rows_are_gone(wrap, tmp_path):
    async def go():
        s = wrap(SQLiteSession("s", str(tmp_path / "g.db")))
        await s.add_items([msg("a")])
        await s.erase()
    asyncio.run(go())
    with sqlite3.connect(tmp_path / "g.db") as c:
        assert c.execute("select count(*) from agent_messages").fetchone() == (0,)
        assert c.execute("select count(*) from agent_sessions").fetchone() == (0,)


def test_unsupported_stores_are_refused(wrap, tmp_path):
    inner = SQLiteSession("s")
    for bad in (AdvancedSQLiteSession(session_id="s", create_tables=True),
                EncryptedSession("s", inner, encryption_key="k" * 44),
                OpenAIConversationsSession(conversation_id="c", openai_client=types.SimpleNamespace()),
                types.SimpleNamespace(session_id="s")):
        with pytest.raises(TypeError):
            wrap(bad)
    with pytest.raises(ValueError):
        wrap(SQLiteSession("a|b"))


def test_empty_session(wrap):
    assert asyncio.run(wrap(SQLiteSession("s")).erase()).before == "sha256:empty"
