"""Lessons, the oracle and sham arms, and the calibration gate (SPEC §4.1, §5, Amendment 2). Offline."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from p0 import calibrate, lessons
from p0.cells import key, scored_runs
from p0.context import NOTES_HEADING, provider
from p0.model import FakeModel, ProviderError
from p0.records import Ledger, runner_digest
from p0.run import _fake_for, main, run_schedule
from p0.agent import run_task
from p0.spec import generate

TASKS = {t.task_id: t for t in generate()}
LESSONS = {x.quirk_id: x for x in lessons.load()}


# ---------------------------------------------------------------- lessons

def test_the_three_signed_lessons():
    assert set(LESSONS) == {"cursor", "idempotency", "retry_ms"}


@pytest.mark.parametrize("q", sorted(LESSONS))
def test_sham_matches_length_and_gives_nothing_away(q):
    x = LESSONS[q]
    assert 0.85 <= len(x.sham) / len(x.statement) <= 1.15
    assert 0.85 <= len(x.sham.split()) / len(x.statement.split()) <= 1.15
    assert x.key_terms
    for k in x.key_terms:
        assert k.lower() in x.statement.lower(), f"{k} is not in the lesson, so checking the sham for it is vacuous"
        assert k.lower() not in x.sham.lower()


def _copy(tmp_path, edit):
    data = json.loads(lessons.LESSONS_PATH.read_text(encoding="utf-8"))
    edit(data["lessons"][0])
    p = tmp_path / "lessons.json"
    p.write_text(json.dumps(data))
    return p


def test_unedited_copy_loads(tmp_path):
    assert len(lessons.load(_copy(tmp_path, lambda e: None))) == 3


@pytest.mark.parametrize("field", ["statement", "sham"])
def test_edited_text_needs_a_new_signoff(tmp_path, field):
    with pytest.raises(lessons.LessonError, match="differs"):
        lessons.load(_copy(tmp_path, lambda e: e.update({field: e[field] + " x"})))


@pytest.mark.parametrize("missing", ["by", "date"])
def test_unsigned_lesson_is_refused(tmp_path, missing):
    with pytest.raises(lessons.LessonError, match="not signed"):
        lessons.load(_copy(tmp_path, lambda e: e["signed_off"].pop(missing)))


# ---------------------------------------------------------------- arms

@pytest.mark.parametrize("arm", ["oracle", "A2", "A3"])
def test_lesson_and_sham_only_inside_scope(arm):
    supplied = 0
    for t in TASKS.values():
        text, receipt = provider(arm).context(t)
        x = LESSONS.get(t.quirk)
        if x is not None and t.in_scope:
            assert text == (x.sham if arm == "A2" else x.statement)
            assert receipt["lesson_id"] == x.lesson_id
            supplied += 1
        else:
            assert text is None and receipt["supplied"] is None and t.family in receipt["reason"]
    assert supplied == 3 * 6


def test_oracle_prompt_carries_the_lesson(tmp_path):
    t = TASKS["cursor-01-heldout"]
    for arm, want, other in (("oracle", LESSONS["cursor"].statement, LESSONS["cursor"].sham),
                             ("A2", LESSONS["cursor"].sham, LESSONS["cursor"].statement)):
        m = _fake_for(t)
        run_task(t, arm, 1, m, Ledger(tmp_path / "l.jsonl"), tmp_path)
        first = m.calls[0][0]["content"]
        assert NOTES_HEADING in first and want in first and other not in first


# ---------------------------------------------------------------- the gate

def scored(**passes):
    """passes: cursor=(A0 passes, oracle passes) out of 15 each, same for idempotency."""
    out, seen = {}, Counter()
    for t, arm, rep in calibrate.cells():
        k = (t.quirk, arm)
        ok = seen[k] < passes[t.quirk][calibrate.ARMS.index(arm)]
        seen[k] += 1
        out[key(t.task_id, arm, rep)] = {
            "open": {"quirk": t.quirk, "arm": arm},
            "close": {"passed": ok, "cost_usd": 0.01, "usage": {"input_tokens": 100, "output_tokens": 10}}}
    return out


def test_design_is_60_cells():
    c = calibrate.cells()
    assert len(c) == 60 and len({key(t.task_id, a, r) for t, a, r in c}) == 60
    assert Counter((t.quirk, a) for t, a, _ in c) == {(q, a): 15 for q in ("cursor", "idempotency") for a in ("A0", "oracle")}
    assert all(t.role == "heldout" for t, _, _ in c)


def test_gate_is_pooled_and_says_when_a_quirk_fails_alone():
    s = scored(cursor=(11, 15), idempotency=(1, 15))  # Haiku's estimate: 73% and 7%, pooled 40%
    assert calibrate.verdict(s) == "PASS"
    assert not any(calibrate.rates(s, q).ok for q in calibrate.QUIRKS)
    r = calibrate.report(s, 0.0)
    assert "GATE: PASS" in r and "not every quirk passes on its own" in r and "11/15" in r and "1/15" in r


def test_no_note_when_every_quirk_passes_alone():
    r = calibrate.report(scored(cursor=(6, 15), idempotency=(6, 15)), 0.0)
    assert "GATE: PASS" in r and "NOTE" not in r


@pytest.mark.parametrize("cur,idem,want", [
    ((3, 15), (0, 15), "PASS"),    # A0 3/30 = 10%, the lower end
    ((2, 15), (0, 15), "FAIL"),    # 2/30
    ((9, 15), (9, 15), "PASS"),    # 18/30 = 60%, the upper end
    ((10, 15), (9, 15), "FAIL"),   # 19/30
    ((5, 10), (5, 9), "PASS"),     # gain 9/30 = exactly 30 pp
    ((5, 9), (5, 9), "FAIL"),      # gain 8/30
])
def test_gate_boundaries(cur, idem, want):
    assert calibrate.verdict(scored(cursor=cur, idempotency=idem)) == want


def test_no_verdict_on_partial_data():
    s = scored(cursor=(6, 15), idempotency=(6, 15))
    s.pop(next(iter(s)))
    assert calibrate.verdict(s) == "INCOMPLETE"
    r = calibrate.report(s, 0.0)
    assert "59 of 60" in r and "GATE" not in r


def test_cost_checkpoint():
    s = scored(cursor=(6, 15), idempotency=(6, 15))
    assert calibrate.projected_total_eur(s, 1.0) == pytest.approx(1.0 + 522 * 0.01)
    assert "COST CHECKPOINT" not in calibrate.report(s, 1.0)
    for r in s.values():
        r["close"]["cost_usd"] = 0.60
    assert "COST CHECKPOINT" in calibrate.report(s, 1.0)


# ---------------------------------------------------------------- the command

def _closed(led, task_id, arm, rep, **over):
    rid = f"{task_id}-{arm}-{rep}-{len(led.events())}"
    led.open({"run_id": rid, "task_id": task_id, "arm": arm, "rep": rep, "quirk": TASKS[task_id].quirk,
              "model": "fake", "token_cap": 1, "kind": "calibrate", "runner_digest": runner_digest(),
              "lessons_digest": lessons.digest(), **over})
    led.close(rid, {"passed": True, "cost_usd": 0.0, "usage": {}})


def test_calibrate_resumes_and_never_adds_reps(tmp_path, capsys):
    led = Ledger(tmp_path / "ledger.jsonl")
    cells = calibrate.cells()
    for t, a, r in cells[:-2]:
        _closed(led, t.task_id, a, r)
    assert main(["calibrate", "--out", str(tmp_path), "--dry-run"]) == 0
    assert len(led.runs()) == 60 and "GATE: FAIL" in capsys.readouterr().out  # the fake model passes everything
    new = [x["open"] for x in led.runs()[58:]]
    assert {(o["task_id"], o["arm"], o["rep"]) for o in new} == {(t.task_id, a, r) for t, a, r in cells[-2:]}
    assert main(["calibrate", "--out", str(tmp_path), "--dry-run"]) == 0
    assert len(led.runs()) == 60 and "GATE: FAIL" in capsys.readouterr().out


def test_estimate_runs_never_count_as_calibration(tmp_path):
    led = Ledger(tmp_path / "ledger.jsonl")
    _closed(led, "cursor-01-heldout", "A0", 1, kind="a0-estimate")
    assert scored_runs(led, "calibrate", "fake") == {}
    _closed(led, "cursor-01-heldout", "A0", 1)
    assert len(scored_runs(led, "calibrate", "fake")) == 1


@pytest.mark.parametrize("field", ["runner_digest", "lessons_digest"])
def test_refuses_to_mix_versions(tmp_path, field):
    led = Ledger(tmp_path / "ledger.jsonl")
    _closed(led, "cursor-01-heldout", "A0", 1, **{field: "other"})
    assert main(["calibrate", "--out", str(tmp_path), "--dry-run"]) == 5
    assert len(led.runs()) == 1


def test_a_finished_calibration_is_still_reported_by_later_code(tmp_path, capsys):
    led = Ledger(tmp_path / "ledger.jsonl")
    for t, a, r in calibrate.cells():
        _closed(led, t.task_id, a, r, runner_digest="older")
    assert main(["calibrate", "--out", str(tmp_path), "--dry-run"]) == 0
    assert len(led.runs()) == 60 and "GATE: FAIL" in capsys.readouterr().out


def test_infra_failures_leave_the_calibration_incomplete(tmp_path, capsys):
    class Down(FakeModel):
        model = "claude-haiku-5-5"

        def complete(self, s, m, t):
            raise ProviderError("HTTP 529 overloaded")
    assert run_schedule("calibrate", tmp_path, "claude-haiku-5-5", False, 1, model_factory=lambda: Down([])) == 0
    out = capsys.readouterr().out
    assert "INCOMPLETE: 0 of 60" in out and "GATE" not in out


def test_arms_are_interleaved(tmp_path):
    class Stop(FakeModel):
        model = "claude-haiku-5-5"

        def complete(self, s, m, t):
            raise ProviderError("HTTP 401", fatal=True)
    assert run_schedule("calibrate", tmp_path, "claude-haiku-5-5", False, 20261203, model_factory=lambda: Stop([])) == 4
    arms = [x[1] for x in json.loads(next(tmp_path.glob("schedule-*.json")).read_text())["order"]]
    assert len(arms) == 60 and 8 <= Counter(arms[:30])["oracle"] <= 22
