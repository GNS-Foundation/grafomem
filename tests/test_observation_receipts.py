"""ADR-0022 — observation receipts: the signer signs what another system observed, and says so."""
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastapi.testclient import TestClient

from aml.cloud.signer import (
    ChainedJsonlLog, LedgerSigner, create_signer_app, evidence_digest, observation_matches,
    receipt_payload, verify_entries,
)

H = {"Authorization": "Bearer tok"}

# What a gateway control plane would send after observing a revocation (synthetic).
EVIDENCE = {
    "event": "subscription.revoked",
    "subscription": "0b6c1d0e-0000-4000-8000-000000000001",
    "observed": "data-plane",
    "checks": {"C5.key": {"expected": 401, "got": 401, "attempts": 2}},
}
OBS = {"subject": "subscription:0b6c1d0e-0000-4000-8000-000000000001", "state": "REVOKED",
       "level": "data-plane", "observer": "gateway-worker", "evidence": EVIDENCE,
       "observed_at": "2026-12-15T10:00:00.123+00:00", "ref": "audit:4711", "caller": "control-plane"}


def _svc(tmp_path, observations=True):
    key = ed25519.Ed25519PrivateKey.generate()
    s = LedgerSigner(key, "obs-k", ChainedJsonlLog(str(tmp_path / "log.jsonl")), observations=observations)
    return s, TestClient(create_signer_app(s, "tok")), key


def test_off_by_default_so_an_erasure_signer_never_mixes_in_observations(tmp_path):
    s, c, _ = _svc(tmp_path, observations=False)
    assert c.get("/v1/sign/health", headers=H).json()["observations"] is False
    assert c.post("/v1/sign/observation", headers=H, json=OBS).status_code == 404
    assert s.entries() == []


def test_needs_the_bearer_token(tmp_path):
    _, c, _ = _svc(tmp_path)
    assert c.post("/v1/sign/observation", json=OBS).status_code == 401


def test_receipt_says_who_observed_what_and_at_which_level(tmp_path):
    s, c, key = _svc(tmp_path)
    r = c.post("/v1/sign/observation", headers=H, json=OBS)
    assert r.status_code == 200, r.text
    rd = r.json()["receipt"]
    assert rd["scope"] == OBS["subject"] and rd["after"] == "REVOKED"
    assert rd["before"] == evidence_digest(EVIDENCE)
    assert rd["basis"] == ("after=caller;before=caller;key=none;kind=observation;level=data-plane;"
                           f"log_prev={'0' * 64};log_seq=0;"
                           "observed_at=2026-12-15T10:00:00.123+00:00;observer=gateway-worker;scope=caller")
    key.public_key().verify(bytes.fromhex(rd["signature"]),
                            receipt_payload(rd["before"], rd["after"], rd["scope"], rd["key_id"],
                                            rd["timestamp"], rd["basis"]))
    entry = r.json()["entry"]
    assert entry["ref"] == "audit:4711" and entry["caller"] == "control-plane"
    # only the digest is kept: no evidence field anywhere in the stored entry
    assert "checks" not in json.dumps(s.entries())
    assert s.verify() == (True, [])


def test_evidence_is_checked_by_digest_and_edits_are_caught(tmp_path):
    s, c, _ = _svc(tmp_path)
    rd = c.post("/v1/sign/observation", headers=H, json=OBS).json()["receipt"]
    assert observation_matches(rd, EVIDENCE)
    assert observation_matches(rd, json.loads(json.dumps(EVIDENCE, indent=2)))   # whitespace/order don't matter
    edited = json.loads(json.dumps(EVIDENCE))
    edited["checks"]["C5.key"]["got"] = 200
    assert not observation_matches(rd, edited)


def test_level_cannot_be_raised_after_signing(tmp_path):
    s, c, key = _svc(tmp_path)
    c.post("/v1/sign/observation", headers=H, json={**OBS, "level": "admin-api"})
    path = str(tmp_path / "log.jsonl")
    e = json.loads(open(path).read().splitlines()[0])
    e["receipt"]["basis"] = e["receipt"]["basis"].replace("level=admin-api", "level=data-plane")
    open(path, "w").write(json.dumps(e) + "\n")
    ok, problems = verify_entries(ChainedJsonlLog(path).entries(), key.public_key())
    assert not ok and any("signature" in p for p in problems)


def test_chain_mixes_with_other_receipts_and_survives_restart(tmp_path):
    s, c, key = _svc(tmp_path)
    c.post("/v1/sign/observation", headers=H, json={**OBS, "state": "ACTIVE"})
    c.post("/v1/sign/observation", headers=H, json=OBS)
    s2 = LedgerSigner(key, "obs-k", ChainedJsonlLog(str(tmp_path / "log.jsonl")), observations=True)
    e = s2.sign_observation(**{**OBS, "state": "revoke-unverified", "level": "admin-api"})["entry"]
    assert e["seq"] == 2 and s2.verify() == (True, [])


def test_erasure_readers_can_tell_an_observation_from_an_erasure(tmp_path):
    """An observation receipt must never read as an erasure claim: its basis says kind=observation,
    and its `before` is an evidence digest, not a store digest. (Parsed here as
    grafomem.runtime.parse_basis does; that import name can be shadowed by the client SDK in CI.)"""
    s, c, _ = _svc(tmp_path)
    rd = c.post("/v1/sign/observation", headers=H, json=OBS).json()["receipt"]
    b = dict(pair.split("=", 1) for pair in rd["basis"].split(";"))
    assert b["kind"] == "observation" and b["key"] == "none"
    assert all(b[k] == "caller" for k in ("before", "scope", "after"))
    assert rd["before"].startswith("evidence-sha256:")


@pytest.mark.parametrize("field,value", [
    ("subject", ""), ("subject", "a|b"), ("subject", "x" * 257),
    ("state", "REVOKED;level=signer"), ("state", "revoked|x"), ("state", ""),
    ("level", "Data Plane"), ("level", "signer;x"), ("observer", "a=b"),
    ("observed_at", "yesterday"), ("evidence", {}),
])
def test_refuses_fields_that_could_forge_the_basis_or_break_the_payload(tmp_path, field, value):
    s, c, _ = _svc(tmp_path)
    assert c.post("/v1/sign/observation", headers=H, json={**OBS, field: value}).status_code == 422
    assert s.entries() == []


def test_refuses_oversized_evidence(tmp_path):
    s, c, _ = _svc(tmp_path)
    big = {"blob": "x" * (64 * 1024)}
    assert c.post("/v1/sign/observation", headers=H, json={**OBS, "evidence": big}).status_code == 422


def test_entries_verify_under_the_langgraph_adapters_verify_log(tmp_path):
    pytest.importorskip("grafomem_checkpoint")
    from grafomem_checkpoint import verify_log
    s, c, key = _svc(tmp_path)
    c.post("/v1/sign/observation", headers=H, json=OBS)
    ok, problems = verify_log(c.get("/v1/sign/entries", headers=H).json(), {"obs-k": key.public_key()})
    assert ok, problems
