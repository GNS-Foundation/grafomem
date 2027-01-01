"""grafomem.receipt_log / receipt_signer (ADR-0024).

In tests/runtime because the main suite puts the SDK, also named `grafomem`, first on the path.
"""
import multiprocessing
import socket
import threading
import time

import pytest

pytest.importorskip("numpy")
pytest.importorskip("structlog")
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from grafomem.receipt_log import FileReceiptLog, InMemoryReceiptLog, _position_problem, verify_log  # noqa: E402
from grafomem.receipt_signer import (  # noqa: E402
    LocalReceiptSigner, PendingReceipts, RemoteReceiptSigner, SignerUnavailable,
)

SEED = b"\x07" * 32
KEY = Ed25519PrivateKey.from_private_bytes(SEED)


def _worker(path, n):
    for i in range(n):
        s = LocalReceiptSigner(Ed25519PrivateKey.from_private_bytes(SEED), "k", FileReceiptLog(path))
        s.sign_and_record("b", "erased", f"s{i}")


def test_many_processes_extend_one_chain(tmp_path):
    pytest.importorskip("fcntl")
    path = str(tmp_path / "log.jsonl")
    ps = [multiprocessing.get_context("spawn").Process(target=_worker, args=(path, 10)) for _ in range(3)]
    [p.start() for p in ps]
    [p.join() for p in ps]
    entries = FileReceiptLog(path).entries()
    assert len(entries) == 30
    assert verify_log(entries, {"k": KEY.public_key()}) == (True, [])


def test_removed_entry_and_head(tmp_path):
    log = InMemoryReceiptLog()
    s = LocalReceiptSigner(KEY, "k", log)
    for i in range(3):
        s.sign_and_record("b", "erased", f"s{i}")
    e, keys = log.entries(), {"k": KEY.public_key()}
    assert not verify_log([e[0], e[2]], keys)[0]
    assert verify_log(e[:2], keys)[0]                                     # a cut tail doesn't show...
    assert not verify_log(e[:2], keys, head=(2, e[2]["entry_hash"]))[0]   # ...without a kept head


def test_unusable_log_fails_preflight(tmp_path):
    bad = tmp_path / "log.jsonl"
    bad.write_text("{half a li")
    for path in (bad, tmp_path):
        with pytest.raises(SignerUnavailable):
            LocalReceiptSigner(KEY, "k", FileReceiptLog(str(path))).preflight()
    fresh = tmp_path / "new.jsonl"
    LocalReceiptSigner(KEY, "k", FileReceiptLog(str(fresh))).preflight()
    assert not fresh.exists()


def test_matches_the_langgraph_copy(tmp_path):
    old = pytest.importorskip("grafomem_checkpoint")
    a, b = str(tmp_path / "a.jsonl"), str(tmp_path / "b.jsonl")
    LocalReceiptSigner(KEY, "k", FileReceiptLog(a)).sign_and_record("b", "erased", "s")
    old.LocalReceiptSigner(KEY, "k", old.FileReceiptLog(b)).sign_and_record("b", "erased", "s")
    keys = {"k": KEY.public_key()}
    assert old.verify_log(old.FileReceiptLog(a).entries(), keys) == (True, [])
    assert verify_log(FileReceiptLog(b).entries(), keys) == (True, [])


def test_position_rule_matches_the_signer():
    signer = pytest.importorskip("aml.cloud.signer")
    for basis in (None, "before=caller", "log_prev=aa;log_seq=1", "log_prev=aa;log_seq=2", "log_seq=1"):
        for seq, prev in ((1, "aa"), (1, "bb")):
            assert _position_problem({"basis": basis}, seq, prev) == signer.position_problem({"basis": basis}, seq, prev)


def test_remote_signer_and_pending(tmp_path):
    uvicorn = pytest.importorskip("uvicorn")
    from aml.cloud.signer import ChainedJsonlLog, LedgerSigner, create_signer_app
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    pending = PendingReceipts(str(tmp_path / "p.jsonl"))
    pending.add("s1", "b", "erased", "2027-01-01T00:00:00+00:00", "down")
    with pytest.raises(SignerUnavailable):
        pending.flush(RemoteReceiptSigner(url, "t", timeout=0.5))
    assert len(pending.items()) == 1

    app = create_signer_app(LedgerSigner(KEY, "ledger", ChainedJsonlLog(str(tmp_path / "l.jsonl"))), "t")
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    while not server.started:
        time.sleep(0.02)
    try:
        r = RemoteReceiptSigner(url, "t")
        assert pending.flush(r) == 1 and pending.items() == []
        entry = r.entries()[0]
        assert entry["caller_erased_at"] == "2027-01-01T00:00:00+00:00"
        assert verify_log(r.entries(), {r.key_id: r.public_key()}) == (True, [])
        with pytest.raises(SignerUnavailable):
            RemoteReceiptSigner(url, "wrong").preflight()
    finally:
        server.should_exit = True
        th.join()
