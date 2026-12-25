"""ADR-0023 — removing or moving an entry shows even when the chain hashes are recomputed."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from aml.cloud.signer import GENESIS_HASH, ChainedJsonlLog, LedgerSigner, entry_hash, verify_entries


def rechain(entries):
    """What an editor without the key can do: renumber and recompute every hash."""
    out, prev = [], GENESIS_HASH
    for i, e in enumerate(entries):
        e = {**e, "seq": i, "prev_entry_hash": prev, "entry_hash": entry_hash(prev, e["receipt"])}
        prev = e["entry_hash"]
        out.append(e)
    return out


@pytest.fixture
def signer(tmp_path):
    return LedgerSigner(ed25519.Ed25519PrivateKey.generate(), "k", ChainedJsonlLog(str(tmp_path / "l")), observations=True)


def fill(s, n=5, version=2):
    for i in range(n):
        s.sign_receipt(before=f"b{i}", after="erased", scope=f"t{i}", version=version)
    return s.entries()


EDITS = {
    "first removed": lambda e: e[1:],
    "middle removed": lambda e: e[:2] + e[3:],
    "two swapped": lambda e: [e[0], e[2], e[1], *e[3:]],
    "one repeated": lambda e: [*e[:3], e[2], *e[3:]],
}


@pytest.mark.parametrize("edit", EDITS.values(), ids=EDITS)
def test_recomputed_chain_is_caught(signer, edit):
    e = fill(signer)
    assert verify_entries(e, signer.public_key()) == (True, [])
    ok, problems = verify_entries(rechain(edit(e)), signer.public_key())
    assert not ok and all("not at the place" in p for p in problems)


def test_observations_sign_their_place_too(signer):
    for i in range(3):
        signer.sign_observation(subject=f"run:{i}", state="supplied", level="l", evidence={"i": i}, observer="o")
    e = signer.entries()
    assert verify_entries(rechain([e[0], e[2]]), signer.public_key())[0] is False


def test_a_later_signed_place_protects_an_older_v1_entry(signer):
    fill(signer, 3, version=1)
    old = signer.entries()
    assert verify_entries(rechain(old[:1] + old[2:]), signer.public_key())[0] is True   # v1 alone: not covered
    e = fill(signer, 1)
    assert verify_entries(e, signer.public_key()) == (True, [])
    assert verify_entries(rechain(e[:1] + e[2:]), signer.public_key())[0] is False


def test_removed_tail_shows_only_against_a_kept_head(signer):
    e = fill(signer)
    head = (4, e[4]["entry_hash"])
    assert verify_entries(e, signer.public_key(), head=head) == (True, [])
    assert verify_entries(e[:4], signer.public_key()) == (True, [])
    assert verify_entries(e[:4], signer.public_key(), head=head)[0] is False
    e = fill(signer, 1)                                                                 # the log grew: still fine
    assert verify_entries(e, signer.public_key(), head=head) == (True, [])


def test_parallel_callers_each_sign_the_place_they_get(signer):
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: signer.sign_receipt(before="b", after="a", scope=str(i), version=2), range(40)))
    assert len(signer.entries()) == 40 and signer.verify() == (True, [])
