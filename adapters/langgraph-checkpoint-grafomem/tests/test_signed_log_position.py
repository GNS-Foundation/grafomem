"""ADR-0023 in the adapter's verifier: same verdicts as the signer's own."""
import pytest

pytest.importorskip("aml.cloud.signer")
from aml.cloud import signer as sv  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: E402

from grafomem_checkpoint import receipt_log as rl  # noqa: E402
from grafomem_checkpoint import verify_log  # noqa: E402


def rechain(entries):
    out, prev = [], sv.GENESIS_HASH
    for i, e in enumerate(entries):
        e = {**e, "seq": i, "prev_entry_hash": prev, "entry_hash": sv.entry_hash(prev, e["receipt"])}
        prev = e["entry_hash"]
        out.append(e)
    return out


def test_verify_log_agrees_with_the_signer(tmp_path):
    key = ed25519.Ed25519PrivateKey.generate()
    s = sv.LedgerSigner(key, "k", sv.ChainedJsonlLog(str(tmp_path / "l")))
    for i in range(5):
        s.sign_receipt(before="b", after="erased", scope=f"t{i}", version=2 if i else 1)
    e, pub = s.entries(), key.public_key()
    head = (4, e[4]["entry_hash"])
    for log, kept, want in ((e, None, True), (rechain(e[1:]), None, False), (rechain(e[:2] + e[3:]), None, False),
                            (rechain([e[0], e[2], e[1], *e[3:]]), None, False), (e[:4], None, True), (e[:4], head, False),
                            (e, head, True)):
        assert verify_log(log, {"k": pub}, head=kept)[0] is want
        assert sv.verify_entries(log, pub, head=kept)[0] is want
    assert verify_log(iter(e), {"k": pub}, head=head) == (True, [])
    for x in e:
        for seq, prev in ((x["seq"], x["prev_entry_hash"]), (9, x["prev_entry_hash"])):
            assert rl._position_problem(x["receipt"], seq, prev) == sv.position_problem(x["receipt"], seq, prev)
