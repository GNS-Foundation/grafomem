"""ADR-0021 — the signer observes the store, and the receipt says what it observed.

Forum #4137 post 16: "the saver still hands [the signer] the claim, before digest and after state
included. So a buggy or compromised saver can still get a validly signed receipt for the wrong
thread, or for a digest it made up." These tests show that, with a store-observing signer, it
can't — and that the receipt's signed `basis` says which claims the signer checked.

Non-vacuity: every refusal below is shown to bite on a real store, through the real HTTP signer:
  * the digest comes from the signer's own read; a tampered ticket is refused,
  * deleting the wrong thread is refused at complete (the claimed thread is still there),
  * a partial delete is refused,
  * a ticket completes once,
  * the basis is inside the signature: stripping or editing it breaks verification,
  * (C) a key claim the signer's own key record contradicts is refused; a destroyed key is
    never recreated,
  * (Postgres) the signer's role cannot write.
"""
from __future__ import annotations

import os
import sqlite3

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("langgraph.checkpoint.sqlite")   # dev extra

from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver

from grafomem.runtime import Receipt, parse_basis
from grafomem_checkpoint import (
    GrafomemCheckpointSaver, GrafomemSerializer, RemoteReceiptSigner, RemoteKeyStore,
    ThreadKeyManager, ThreadKeyDestroyed, InMemoryReceiptLog,
    ReceiptPending, SignerUnavailable, SignerRefused, verify_log, receipt_to_dict, receipt_from_dict,
)

from test_remote_signer import SignerProcess, TOKEN  # the real signer, on a loopback port

MASTER = "ab" * 32


# ── fixtures ────────────────────────────────────────────────────────────────

def _start(tmp_path, store=None, keys=None, name="s.jsonl", key=None):
    from aml.cloud.signer import LedgerSigner, ChainedJsonlLog, create_signer_app
    sp = SignerProcess.__new__(SignerProcess)
    sp.key = key or ed25519.Ed25519PrivateKey.generate()
    sp.log_path = str(tmp_path / name)
    sp.signer = LedgerSigner(sp.key, "ledger-signer-A", ChainedJsonlLog(sp.log_path), store=store, keys=keys)
    sp.app = create_signer_app(sp.signer, TOKEN)
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); sp.port = s.getsockname()[1]; s.close()
    sp.url = f"http://127.0.0.1:{sp.port}"
    sp._server = None
    sp.start()
    return sp


@pytest.fixture
def sqlite_path(tmp_path):
    return str(tmp_path / "checkpoints.sqlite")


@pytest.fixture
def observed(tmp_path, sqlite_path):
    """A signer with a read-only view of the SQLite checkpoint file (no key authority)."""
    from aml.cloud.signer_stores import SqliteThreadStore
    _make_saver_conn(sqlite_path).close()        # create tables so the signer can open mode=ro
    sp = _start(tmp_path, store=SqliteThreadStore(sqlite_path))
    yield sp
    sp.stop()


def _make_saver_conn(path):
    conn = sqlite3.connect(path, check_same_thread=False)
    SqliteSaver(conn).setup()
    return conn


def _saver(url, tmp_path, sqlite_path, key_manager=None, **kw):
    priv = ed25519.Ed25519PrivateKey.generate()
    serde = GrafomemSerializer(private_key=priv, key_id="checkpoint-key", key_manager=key_manager)
    inner = SqliteSaver(_make_saver_conn(sqlite_path), serde=serde)
    remote = RemoteReceiptSigner(url, TOKEN, timeout=3.0, caller="test-saver")
    return GrafomemCheckpointSaver(inner, receipt_signer=remote,
                                   pending_path=str(tmp_path / "pending.jsonl"), **kw)


def _put(saver, thread_id, step=0):
    cfg = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    cp = empty_checkpoint(); cp["channel_values"] = {"x": f"secret of {thread_id} #{step}"}
    return saver.put(cfg, cp, {"source": "input", "step": step, "writes": {}, "parents": {}}, {})


def _rows(path, thread_id):
    c = sqlite3.connect(path)
    try:
        return sum(c.execute(f"SELECT count(*) FROM {t} WHERE thread_id=?", (thread_id,)).fetchone()[0]
                   for t in ("checkpoints", "writes"))
    finally:
        c.close()


# ── A. the receipt says what it attests ─────────────────────────────────────

def test_v1_receipts_read_as_caller_asserted_and_still_verify():
    k = ed25519.Ed25519PrivateKey.generate()
    ts = "2026-11-13T00:00:00+00:00"
    r = Receipt("d", "erased", "t", "k", ts, k.sign(f"d|erased|t|k|{ts}".encode()))
    assert r.version == 1 and r.verify(k.public_key())
    assert r.attests() == {"before": "caller", "scope": "caller", "after": "caller", "key": "caller"}


def test_signer_and_runtime_agree_on_the_receipt_format():
    from aml.cloud import signer as svc
    from grafomem import runtime as rt
    b = {"before": "signer", "scope": "signer", "after": "signer", "key": "none", "before_at": "2026-12-12T00:00:00+00:00"}
    assert svc.format_basis(b) == rt.format_basis(b)
    for basis in (None, rt.format_basis(b)):
        assert svc.receipt_payload("d", "erased", "t", "k", "ts", basis) == \
            Receipt("d", "erased", "t", "k", "ts", b"", basis).payload()


def test_local_signer_signs_v2_with_every_claim_caller(tmp_path):
    priv = ed25519.Ed25519PrivateKey.generate()
    saver = GrafomemCheckpointSaver(InMemorySaver(serde=GrafomemSerializer(private_key=priv, key_id="k")),
                                    receipt_log=InMemoryReceiptLog())
    cfg = {"configurable": {"thread_id": "l", "checkpoint_ns": ""}}
    saver.put(cfg, empty_checkpoint(), {"source": "input", "step": 0, "writes": {}, "parents": {}}, {})
    saver.delete_thread("l")
    r = saver.last_receipt("l")
    assert r.version == 2 and r.verify(priv.public_key())
    assert r.attests() == {"before": "caller", "scope": "caller", "after": "caller", "key": "none"}


def test_caller_claim_signer_without_store_says_caller_in_the_signed_basis(tmp_path):
    sp = _start(tmp_path)                                  # no store, no keys
    try:
        saver = GrafomemCheckpointSaver(
            InMemorySaver(serde=GrafomemSerializer(private_key=ed25519.Ed25519PrivateKey.generate())),
            receipt_signer=RemoteReceiptSigner(sp.url, TOKEN), pending_path=str(tmp_path / "p.jsonl"))
        assert saver.receipt_signer.store_observed is False
        cfg = {"configurable": {"thread_id": "c", "checkpoint_ns": ""}}
        saver.put(cfg, empty_checkpoint(), {"source": "input", "step": 0, "writes": {}, "parents": {}}, {})
        saver.delete_thread("c")
        r = saver.last_receipt("c")
        assert r.version == 2 and r.verify(sp.key.public_key())
        assert set(r.attests().values()) <= {"caller", "none"}
    finally:
        sp.stop()


def test_basis_is_inside_the_signature(observed, tmp_path, sqlite_path):
    saver = _saver(observed.url, tmp_path, sqlite_path)
    _put(saver, "b"); saver.delete_thread("b")
    r = saver.last_receipt("b")
    pub = observed.key.public_key()
    assert r.verify(pub)
    d = receipt_to_dict(r)
    stripped = dict(d); stripped.pop("basis")
    assert not receipt_from_dict(stripped).verify(pub)                     # strip → fails
    upgraded = dict(d); upgraded["basis"] = d["basis"].replace("after=signer", "after=caller")
    assert not receipt_from_dict(upgraded).verify(pub)                     # edit → fails


# ── B. the signer observes the store ────────────────────────────────────────

def test_store_observed_receipt_digest_and_readback_are_the_signers(observed, tmp_path, sqlite_path):
    saver = _saver(observed.url, tmp_path, sqlite_path)
    _put(saver, "t1", 0); _put(saver, "t1", 1); _put(saver, "other")
    assert saver.receipt_signer.store_observed is True

    saver.delete_thread("t1")
    r = saver.last_receipt("t1")
    assert r.verify(observed.key.public_key())
    a = r.attests()
    assert (a["before"], a["scope"], a["after"], a["key"]) == ("signer", "signer", "signer", "none")
    assert r.before.startswith("store-sha256:")
    assert a["before_at"] < r.timestamp                                    # read before, signed after

    e = saver.audit_log()[-1]
    assert e["rows_before"]["checkpoints"] == 2 and sum(e["rows_after"].values()) == 0
    assert _rows(sqlite_path, "t1") == 0 and _rows(sqlite_path, "other") > 0
    ok, problems = verify_log(saver.audit_log(), saver.inner.serde.trusted_keys)
    assert ok, problems


def test_digest_is_computed_by_the_signer_and_tickets_cannot_be_edited(observed, tmp_path, sqlite_path):
    saver = _saver(observed.url, tmp_path, sqlite_path)
    _put(saver, "t2")
    from aml.cloud.signer_stores import SqliteThreadStore
    expected, _ = SqliteThreadStore(sqlite_path).snapshot("t2")
    t = saver.receipt_signer.begin_erasure("t2")
    assert t["ticket"]["before"] == expected                               # the signer's own read

    saver.inner.delete_thread("t2")
    forged = {"ticket": dict(t["ticket"], before="store-sha256:" + "0" * 64), "ticket_sig": t["ticket_sig"]}
    with pytest.raises(SignerRefused) as ei:
        saver.receipt_signer.complete_erasure(forged, "erased")
    assert ei.value.code == "bad_ticket"
    rcpt, _ = saver.receipt_signer.complete_erasure(t, "erased")          # the honest ticket works
    assert rcpt.before == expected


def test_deleting_the_wrong_thread_is_refused(observed, tmp_path, sqlite_path):
    saver = _saver(observed.url, tmp_path, sqlite_path)
    _put(saver, "X"); _put(saver, "Y")
    real_delete = saver.inner.delete_thread
    saver.inner.delete_thread = lambda _tid: real_delete("Y")             # buggy/compromised saver
    with pytest.raises(ReceiptPending) as ei:
        saver.delete_thread("X")
    assert isinstance(ei.value.cause, SignerRefused) and ei.value.cause.code == "thread_still_present"
    assert saver.last_receipt("X") is None
    assert all(e["receipt"]["scope"] != "X" for e in saver.audit_log())   # nothing signed for X
    assert saver.flush_pending() == 0                                      # and it stays refused
    assert saver.pending()[0]["ticket"]["ticket"]["thread_id"] == "X"


def test_partial_delete_is_refused(observed, tmp_path, sqlite_path):
    saver = _saver(observed.url, tmp_path, sqlite_path)
    cfg = _put(saver, "p")
    saver.put_writes(cfg, [("x", "pending write")], task_id="task-1")
    t = saver.receipt_signer.begin_erasure("p")
    c = sqlite3.connect(sqlite_path); c.execute("DELETE FROM checkpoints WHERE thread_id='p'"); c.commit(); c.close()
    with pytest.raises(SignerRefused) as ei:
        saver.receipt_signer.complete_erasure(t, "erased")
    assert ei.value.code == "thread_still_present"


def test_a_ticket_completes_once_even_across_a_signer_restart(tmp_path, sqlite_path):
    from aml.cloud.signer_stores import SqliteThreadStore
    _make_saver_conn(sqlite_path).close()
    key = ed25519.Ed25519PrivateKey.generate()
    sp = _start(tmp_path, store=SqliteThreadStore(sqlite_path), key=key)
    saver = _saver(sp.url, tmp_path, sqlite_path)
    _put(saver, "r")
    t = saver.receipt_signer.begin_erasure("r")
    saver.inner.delete_thread("r")
    saver.receipt_signer.complete_erasure(t, "erased")
    sp.stop()
    sp2 = _start(tmp_path, store=SqliteThreadStore(sqlite_path), key=key)  # same key, same log
    try:
        saver.receipt_signer.url = sp2.url
        with pytest.raises(SignerRefused) as ei:
            saver.receipt_signer.complete_erasure(t, "erased")
        assert ei.value.code == "ticket_used"
    finally:
        sp2.stop()


def test_store_read_failure_at_begin_deletes_nothing(observed, tmp_path, sqlite_path):
    saver = _saver(observed.url, tmp_path, sqlite_path)
    cfg = _put(saver, "keep")
    observed.signer.store.path = str(tmp_path / "missing.sqlite")         # signer can't read the store
    with pytest.raises(SignerUnavailable):
        saver.delete_thread("keep")
    assert saver.get_tuple(cfg) is not None and saver.pending() == []


def test_signer_down_after_delete_completes_later_with_the_original_ticket(tmp_path, sqlite_path):
    from aml.cloud.signer_stores import SqliteThreadStore
    _make_saver_conn(sqlite_path).close()
    key = ed25519.Ed25519PrivateKey.generate()
    sp = _start(tmp_path, store=SqliteThreadStore(sqlite_path), key=key)
    saver = _saver(sp.url, tmp_path, sqlite_path)
    _put(saver, "late")
    real_complete = saver.receipt_signer.complete_erasure

    def die(*a, **k):
        sp.stop()
        return real_complete(*a, **k)
    saver.receipt_signer.complete_erasure = die
    with pytest.raises(ReceiptPending):
        saver.delete_thread("late")
    assert _rows(sqlite_path, "late") == 0 and saver.last_receipt("late") is None

    sp2 = _start(tmp_path, store=SqliteThreadStore(sqlite_path), key=key)
    try:
        saver.receipt_signer.url = sp2.url
        del saver.receipt_signer.complete_erasure
        assert saver.flush_pending() == 1
        r = saver.last_receipt("late")
        assert r.attests()["before"] == "signer" and r.attests()["before_at"] < r.timestamp
    finally:
        sp2.stop()


# ── C. the signer is the key authority ──────────────────────────────────────

@pytest.fixture
def authority(tmp_path, sqlite_path):
    from aml.cloud.signer_stores import SqliteThreadStore, SignerKeyStore
    _make_saver_conn(sqlite_path).close()
    sp = _start(tmp_path, store=SqliteThreadStore(sqlite_path), keys=SignerKeyStore(str(tmp_path / "keys.json")))
    yield sp
    sp.stop()


def _keyed_saver(sp, tmp_path, sqlite_path):
    km = ThreadKeyManager(MASTER, key_store=RemoteKeyStore(sp.url, TOKEN))
    return _saver(sp.url, tmp_path, sqlite_path, key_manager=km), km


def test_key_destruction_is_checked_by_the_signer(authority, tmp_path, sqlite_path):
    saver, km = _keyed_saver(authority, tmp_path, sqlite_path)
    _put(saver, "k1")
    rec = authority.signer.keys.get("k1")
    assert rec and not rec["destroyed"]                                    # the only stored copy is the signer's
    saver.delete_thread("k1")
    r = saver.last_receipt("k1")
    assert r.after == f"key_destroyed:{rec['fp']}"
    assert r.attests() == {"before": "signer", "scope": "signer", "after": "signer", "key": "signer",
                           "before_at": r.attests()["before_at"]}
    assert authority.signer.keys.get("k1") == {"destroyed": True, "fp": rec["fp"]}


def test_a_key_claim_the_signer_contradicts_is_refused(authority, tmp_path, sqlite_path):
    saver, km = _keyed_saver(authority, tmp_path, sqlite_path)
    _put(saver, "k2")
    fp = authority.signer.keys.get("k2")["fp"]
    t = saver.receipt_signer.begin_erasure("k2")
    saver.inner.delete_thread("k2")                                        # rows gone, key NOT destroyed
    for after, code in ((f"key_destroyed:{fp}", "key_still_present"),
                        ("erased", "key_still_present")):
        with pytest.raises(SignerRefused) as ei:
            saver.receipt_signer.complete_erasure(t, after)
        assert ei.value.code == code
    km.destroy_key("k2")
    with pytest.raises(SignerRefused) as ei:
        saver.receipt_signer.complete_erasure(t, "key_destroyed:" + "f" * 16)
    assert ei.value.code == "key_fingerprint_mismatch"
    rcpt, _ = saver.receipt_signer.complete_erasure(t, f"key_destroyed:{fp}")
    assert rcpt.attests()["key"] == "signer"


def test_a_destroyed_key_is_never_recreated(authority, tmp_path, sqlite_path):
    saver, km = _keyed_saver(authority, tmp_path, sqlite_path)
    _put(saver, "k3"); saver.delete_thread("k3")
    km2 = ThreadKeyManager(MASTER, key_store=RemoteKeyStore(authority.url, TOKEN))   # a fresh process
    with pytest.raises(ThreadKeyDestroyed):
        km2.get_key("k3")
    from aml.cloud.signer_stores import KeyRecordConflict
    with pytest.raises(KeyRecordConflict):
        authority.signer.keys.put("k3", {"wrapped": "00", "fp": "x"})


# ── B on Postgres: the role the signer uses cannot write ────────────────────

PG = os.environ.get("GRAFOMEM_TEST_PG_DSN")           # superuser DSN for a throwaway database


@pytest.mark.skipif(not PG, reason="set GRAFOMEM_TEST_PG_DSN to run the Postgres tests")
def test_postgres_store_observed_with_a_select_only_role(tmp_path):
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from aml.cloud.signer_stores import PostgresThreadStore

    db = "gm_" + os.urandom(4).hex()
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {db}")
    base = PG.rsplit("/", 1)[0]
    owner_dsn = f"{base}/{db}"
    role, pw = "signer_" + os.urandom(3).hex(), os.urandom(8).hex()
    try:
        with PostgresSaver.from_conn_string(owner_dsn) as tmp:
            tmp.setup()
        with psycopg.connect(owner_dsn, autocommit=True) as c:
            c.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{pw}'")
            c.execute(f"GRANT SELECT ON checkpoints, checkpoint_blobs, checkpoint_writes TO {role}")
        from psycopg.conninfo import make_conninfo
        signer_dsn = make_conninfo(owner_dsn, user=role, password=pw)   # same db, the SELECT-only role

        with psycopg.connect(signer_dsn, autocommit=True) as c:          # NON-VACUITY: the role can't write
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("DELETE FROM checkpoints")

        sp = _start(tmp_path, store=PostgresThreadStore(signer_dsn))
        try:
            with psycopg.connect(owner_dsn, autocommit=True) as conn:
                priv = ed25519.Ed25519PrivateKey.generate()
                inner = PostgresSaver(conn, serde=GrafomemSerializer(private_key=priv))
                saver = GrafomemCheckpointSaver(inner, receipt_signer=RemoteReceiptSigner(sp.url, TOKEN),
                                                pending_path=str(tmp_path / "pg-pending.jsonl"))
                _put(saver, "pg1", 0); _put(saver, "pg1", 1); _put(saver, "pg-other")
                saver.delete_thread("pg1")
                r = saver.last_receipt("pg1")
                assert r.verify(sp.key.public_key()) and r.before.startswith("store-sha256:")
                a = r.attests()
                assert (a["before"], a["scope"], a["after"]) == ("signer", "signer", "signer")
                e = saver.audit_log()[-1]
                assert e["store_kind"] == "postgres" and e["rows_before"]["checkpoints"] == 2

                # wrong thread, on Postgres too
                real = inner.delete_thread
                inner.delete_thread = lambda _t: real("pg-other")
                _put(saver, "pg2")
                with pytest.raises(ReceiptPending) as ei:
                    saver.delete_thread("pg2")
                assert ei.value.cause.code == "thread_still_present"
        finally:
            sp.stop()
    finally:
        with psycopg.connect(PG, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
            c.execute(f"DROP ROLE IF EXISTS {role}")
