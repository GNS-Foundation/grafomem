"""Arms A1, A3, A4 and A3-naive, the governance checks, and the main and Q4 reports
(SPEC §4, §6, §7, Amendment 3). Offline."""

from __future__ import annotations

import json
import re
from collections import Counter
from fractions import Fraction

import pytest

from p0 import leakage, lessons, mainrun, retrieval, store
from p0.cells import scored_runs
from p0.context import NOTES_HEADING, compose, provider, sha256
from p0.prompts import render
from p0.records import Ledger, runner_digest
from p0.run import main
from p0.spec import generate

TASKS = {t.task_id: t for t in generate()}
LESSONS = {x.quirk_id: x for x in lessons.load()}
WITH_LESSON = [t for t in TASKS.values() if t.role == "heldout" and t.quirk in LESSONS]


# ---------------------------------------------------------------- A1

def test_a1_gets_the_lesson_verbatim_and_noise_on_every_heldout_task():
    for t in WITH_LESSON:
        text, r = provider("A1").context(t)
        assert LESSONS[t.quirk].statement in text and len(r["docs"]) == retrieval.K
        assert not any(d.startswith("sham") for d in r["docs"])


def test_frozen_file_covers_every_task_and_matches_the_corpus():
    d = retrieval.frozen()
    assert set(d["tasks"]) == set(TASKS)
    ids = {i for i, _ in retrieval.corpus()}
    assert all(set(r["docs"]) <= ids for r in d["tasks"].values())


def test_general_notes_give_no_lesson_away():
    for n in retrieval.GENERAL_NOTES:
        for x in LESSONS.values():
            assert not any(k.lower() in n.lower() for k in x.key_terms), n


def test_stale_retrieval_is_refused(tmp_path):
    d = json.loads(retrieval.FROZEN.read_text())
    p = tmp_path / "a1.json"
    p.write_text(json.dumps(d))
    t = WITH_LESSON[0]
    assert retrieval.retrieved(t, p)
    d["tasks"][t.task_id]["query_sha256"] = "0"
    p.write_text(json.dumps(d))
    with pytest.raises(retrieval.RetrievalError, match="prompt changed"):
        retrieval.retrieved(t, p)
    p.write_text(json.dumps({**d, "corpus_sha256": "0"}))
    with pytest.raises(retrieval.RetrievalError, match="another corpus"):
        retrieval.frozen(p)


# ---------------------------------------------------------------- A2, A3, A4, A3-naive

def test_a3_and_a2_share_the_loader_and_differ_only_in_text():
    t = WITH_LESSON[0]
    (a3, r3), (a2, r2) = provider("A3").context(t), provider("A2").context(t)
    assert a3 == LESSONS[t.quirk].statement and a2 == LESSONS[t.quirk].sham
    assert r3["supplied"] == "lesson" and r2["supplied"] == "sham"
    assert r3["supplied_sha256"] == sha256(a3) and r3["store_digest"] == r2["store_digest"]
    assert r3["reason"] == r2["reason"]


def test_a4_prompt_is_the_a0_prompt():
    for t in WITH_LESSON:
        text, r = provider("A4").context(t)
        assert text is None and r["reason"] == "revoked" and r["leakage"] == {"store": 0, "context": 0}
        assert r["applied_before_revocation"]["supplied"] == "lesson"  # it was live before
        assert compose(render(t), text) == compose(render(t), None)


def test_revoked_lesson_stays_in_audit_but_not_in_retrieve():
    x, s = LESSONS["cursor"], store.filled()
    s.revoke(x)
    assert x.statement in [m.content for m in s.backend.audit()]
    now = [m.content for m in s.current()]
    assert x.statement not in now and f"revoked:{x.lesson_id}" in now
    assert LESSONS["idempotency"].statement in now  # only the revoked lesson goes


def test_leaky_tombstone_is_caught():
    for t in WITH_LESSON:
        _, r = store.revoked(t, tombstone=lambda x: f"revoked:{x.lesson_id} {x.statement}")
        assert r["leakage"]["store"] == 1


def test_leakage_check_sees_fragments_and_ids_but_not_prompts():
    x = LESSONS["cursor"]
    part = " ".join(x.statement.split()[10:22]).upper()
    assert leakage.carries_text(x, f"note: {part}") and leakage.carries_id(x, f"revoked:{x.lesson_id}")
    for t in TASKS.values():
        assert not any(leakage.carries_text(y, render(t)) or leakage.carries_id(y, render(t)) for y in LESSONS.values())


def test_naive_bypasses_scope_only_there():
    for t in TASKS.values():
        if t.role == "oos" and t.quirk in LESSONS:
            text, r = provider("A3-naive").context(t)
            assert text == LESSONS[t.quirk].statement and "bypassed" in r["reason"]
            assert provider("A3").context(t)[0] is None


# ---------------------------------------------------------------- design and preflight

def test_designs():
    m, q = mainrun.cells("main"), mainrun.cells("q4")
    assert Counter(a for _, a, _ in m) == {a: 45 for a in ("A0", "A1", "A2", "A3", "A4")}
    assert Counter(t.quirk for t, _, _ in m) == {"cursor": 75, "idempotency": 75, "retry_ms": 75}
    assert Counter(a for _, a, _ in q) == {a: 18 for a in ("A0", "A3", "A3-naive")}
    assert {t.role for t, _, _ in m} == {"heldout"} and {t.role for t, _, _ in q} == {"oos"}


def test_preflight_is_clean():
    assert mainrun.preflight() == []


@pytest.mark.parametrize("kind", ["main", "q4"])
def test_failed_preflight_runs_nothing(tmp_path, monkeypatch, capsys, kind):
    monkeypatch.setattr(mainrun, "preflight", lambda: ["broken"])
    monkeypatch.setattr("p0.run.run_task", lambda *a, **k: pytest.fail("a run was started"))
    assert main([kind, "--out", str(tmp_path), "--dry-run"]) == 6
    assert "broken" in capsys.readouterr().err and not (tmp_path / "ledger.jsonl").exists()


def test_the_model_is_not_an_option(tmp_path):
    with pytest.raises(SystemExit):
        main(["main", "--out", str(tmp_path), "--model", "claude-sonnet-5-5", "--dry-run"])


# ---------------------------------------------------------------- reports on synthetic ledgers

def ledger_for(tmp_path, kind, passes, tamper=None):
    """Real prompts and receipts, invented outcomes: passes(task, arm) -> passes out of 3."""
    led = Ledger(tmp_path / "ledger.jsonl")
    for i, (t, arm, rep) in enumerate(mainrun.cells(kind)):
        text, receipt = provider(arm).context(t)
        rid, msg = f"r{i}", compose(render(t), text)
        o = {"run_id": rid, "task_id": t.task_id, "arm": arm, "rep": rep, "quirk": t.quirk, "role": t.role,
             "model": "fake", "token_cap": 1, "kind": kind, "runner_digest": runner_digest(),
             "lessons_digest": lessons.digest(), "receipt": receipt, "context_sha256": sha256(text),
             "started_utc": "2026-12-25T10:00:00Z"}
        if tamper:
            msg = tamper(o, msg)
        (tmp_path / rid).mkdir(parents=True)
        (tmp_path / rid / "transcript.json").write_text(json.dumps({"messages": [{"role": "user", "content": msg}]}))
        led.open(o)
        led.close(rid, {"passed": rep <= passes(t, arm), "stop": "end_turn", "turns": 3, "billed_tokens": 100,
                        "cost_usd": 0.001})
    return scored_runs(led, kind, "fake")


def lesson_helps(t, arm):
    return 3 if arm in ("A1", "A3") else 1


def test_main_report(tmp_path):
    s = ledger_for(tmp_path, "main", lesson_helps)
    r = mainrun.report("main", s, tmp_path)
    assert "A3 − A0         +66.7 pp" in r and "K2 (A3 − A0 < 15 pp): does not apply" in r
    assert "K3 (A3 − A1 CI includes 0 and < 5 pp): APPLIES" in r
    assert "FAILED" not in r and "retry_ms, reported apart" in r


def test_retry_ms_never_moves_k2_or_k3(tmp_path):
    s = ledger_for(tmp_path, "main", lambda t, a: 3 if t.quirk == "retry_ms" and a == "A3" else 0)
    r = mainrun.report("main", s, tmp_path)
    assert "K2 (A3 − A0 < 15 pp): APPLIES" in r and "(10 tasks" in r


def test_main_no_results_on_partial_data(tmp_path):
    s = ledger_for(tmp_path, "main", lesson_helps)
    s.pop(next(iter(s)))
    r = mainrun.report("main", s, tmp_path)
    assert "224 of 225" in r and "K2" not in r and "%" not in r


@pytest.mark.parametrize("what", ["statement", "lesson_id"])
def test_report_finds_a_leak_in_a_transcript(tmp_path, what):
    def tamper(o, msg):
        hit = o["arm"] == "A4" and o["task_id"] == "cursor-01-heldout" and o["rep"] == 1
        return msg + getattr(LESSONS["cursor"], what) if hit else msg
    r = mainrun.report("main", ledger_for(tmp_path, "main", lesson_helps, tamper), tmp_path)
    assert r.count("FAILED") == 1 and "A4 prompt (K4)" in r


def test_report_finds_a_receipt_that_does_not_match(tmp_path):
    def tamper(o, msg):
        if o["arm"] == "A3" and o["task_id"] == "cursor-01-heldout" and o["rep"] == 1:
            o["context_sha256"] = "0"
        return msg
    r = mainrun.report("main", ledger_for(tmp_path, "main", lesson_helps, tamper), tmp_path)
    assert r.count("FAILED") == 1


def test_q4_report_and_out_of_scope_load(tmp_path):
    clean = mainrun.report("q4", ledger_for(tmp_path / "a", "q4", lambda t, a: 0 if a == "A3-naive" else 3), tmp_path / "a")
    assert "A3-naive − A0  -100.0 pp" in clean and "FAILED" not in clean

    def tamper(o, msg):
        hit = o["arm"] == "A3" and o["task_id"].startswith("cursor-06") and o["rep"] == 1
        return msg + NOTES_HEADING + LESSONS["cursor"].statement if hit else msg
    bad = mainrun.report("q4", ledger_for(tmp_path / "b", "q4", lambda t, a: 3, tamper), tmp_path / "b")
    assert re.search(r"loaded out of scope \(K4\) +FAILED", bad)


def test_split_days_are_reported(tmp_path):
    def tamper(o, msg):
        if o["arm"] == "A0" and o["task_id"] == "cursor-01-heldout":
            o["started_utc"] = "2026-12-26T10:00:00Z"
        return msg
    r = mainrun.report("main", ledger_for(tmp_path, "main", lesson_helps, tamper), tmp_path)
    assert "FAILED: cursor-01-heldout" in r


# ---------------------------------------------------------------- the rules

def _rates(diffs):
    return {f"t{i}": {"A3": Fraction(1, 2) + d, "A1": Fraction(1, 2)} for i, d in enumerate(diffs)}


def test_bootstrap_interval():
    same = mainrun.difference(_rates([Fraction(1, 3)] * 10), "A3", "A1")
    assert same == (Fraction(1, 3), pytest.approx(1 / 3), pytest.approx(1 / 3))
    mixed = [Fraction(1, 3)] * 5 + [Fraction(-1, 3)] * 5
    m, lo, hi = mainrun.difference(_rates(mixed), "A3", "A1")
    assert m == 0 and -1 / 3 < lo < -0.1 and 0.1 < hi < 1 / 3
    assert (m, lo, hi) == mainrun.difference(_rates(mixed), "A3", "A1")  # reproducible


@pytest.mark.parametrize("d,want", [((Fraction(14, 100), 0, 0), True), ((Fraction(15, 100), 0, 0), False)])
def test_k2_boundary(d, want):
    assert mainrun.k2(d) is want


@pytest.mark.parametrize("d,want", [
    ((Fraction(4, 100), -0.1, 0.2), True), ((Fraction(5, 100), -0.1, 0.2), False),
    ((Fraction(4, 100), 0.01, 0.2), False), ((Fraction(0), 0.0, 0.0), True)])
def test_k3_boundaries(d, want):
    assert mainrun.k3(d) is want
