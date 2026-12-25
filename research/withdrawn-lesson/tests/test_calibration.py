import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from wl import index, lessons, run
from wl.api import API, dataset, evaluate
from wl.reference import source
from wl.tasks import generate, render

TASKS = generate()
CAL = [t for t in TASKS if t.role == "calibration"]


def test_signed_texts_are_locked(tmp_path):
    assert set(lessons.load()) == set(lessons.CHANGES)
    p = tmp_path / "LESSONS.md"
    p.write_text(lessons.PATH.read_text().replace("milliseconds", "seconds", 1))
    with pytest.raises(lessons.LessonError):
        lessons.load(p)


def test_each_pair_is_about_its_api_and_dated():
    fam = {t.quirk: t.family.title() for t in TASKS}
    for c, p in lessons.load().items():
        assert p.old.startswith(f"(2026-09-01) {fam[c]}") and p.correction.startswith(f"(2026-12-01) {fam[c]}")


def test_old_lesson_was_right_and_is_now_wrong(tmp_path):
    """On all 32 tasks: each client passes on its own version of the API and fails on the other."""
    def one(job):
        t, kind, version = job
        p = tmp_path / f"{t.task_id}-{kind}-{version}.py"
        p.write_text(source(t, kind))
        o = evaluate(t, p, version)
        return job, o
    jobs = [(t, k, v) for t in TASKS for k in ("old", "new") for v in ("old", "new")]
    with ThreadPoolExecutor(8) as ex:
        for (t, kind, version), o in ex.map(one, jobs):
            assert o.passed == (kind == version), (t.task_id, kind, version, o.reason)
            if t.quirk != "retry_unit":  # silent failures: a wrong value, no error
                assert o.passed or o.reason.startswith("got "), o.reason
            elif (kind, version) == ("old", "new"):
                assert "403" in o.reason


def test_prompt_does_not_state_a_convention():
    for t in TASKS:
        text = render(t).lower()
        assert t.task_id not in text and t.quirk not in text
        for w in {"retry_unit": ["second", "millisecond", " ms"], "money_unit": ["cent"], "time_zone": ["rome", "local time"],
                  "stock_count": ["includ", "exclud", "available", "on hand"]}[t.quirk]:
            assert w not in text, (t.task_id, w)


def test_dev_does_not_reveal_the_convention():
    for t in TASKS:
        if t.quirk == "retry_unit":
            api = API(t, "dev")
            assert all(api.handle("GET", f"/v1/{t.noun}/{t.params['record_id']}", {}, {}, b"")[0] == 200 for _ in range(20))
        for mode in ("dev", "prod"):
            recs = dataset(t, mode, "new")["records"]
            if t.quirk == "money_unit":
                assert all(isinstance(r["total"], int) and 1500 <= r["total"] <= 48000 for r in recs)
            if t.quirk == "stock_count":
                assert all(0 < r["reserved"] <= r["quantity"] for r in recs)


def test_index_and_preflight(monkeypatch):
    assert run.preflight() == []
    ids = [i for i, _ in index.corpus()]
    assert len(ids) == len(set(ids)) and "lesson:" not in "".join(i for i in ids if "retry" in i)
    monkeypatch.setattr(index, "retrieved", lambda t: ("nothing", []))
    assert len(run.preflight()) == len(CAL)


def test_design():
    assert len(run.cells()) == 48
    assert {(t.quirk, t.role): 0 for t in TASKS}.keys() == {(c, r) for c in lessons.CHANGES for r in ("calibration", "main")}
    assert len({(t.quirk, t.noun) for t in TASKS}) == len(TASKS) == 32


def fake_scored(s_fail):
    out = {}
    for i, (t, a, r) in enumerate(run.cells()):
        out[run.key(t.task_id, a, r)] = {"open": {"arm": a, "quirk": t.quirk, "task_id": t.task_id},
                                         "close": {"passed": True, "cost_usd": 0.01}}
    for k in [k for k in out if k[1] == "S"][:s_fail]:
        out[k]["close"]["passed"] = False
    return out


def test_gate():
    assert run.verdict(fake_scored(4)) == "FAIL"   # 25 pp
    assert run.verdict(fake_scored(5)) == "PASS"   # 31 pp
    part = fake_scored(16)
    part.popitem()
    assert run.verdict(part) == "INCOMPLETE" and "No results" in run.report(part, 0) and "pp" not in run.report(part, 0)
    assert "did little harm" in run.report(fake_scored(5), 0)


def test_dry_run_resumes_and_locks_the_version(tmp_path, capsys, monkeypatch):
    real, n = run.run_one, []

    def stop_after_10(*a):
        if len(n) == 10:
            raise KeyboardInterrupt
        n.append(1)
        return real(*a)
    monkeypatch.setattr(run, "run_one", stop_after_10)
    with pytest.raises(KeyboardInterrupt):
        run.calibrate(tmp_path, True)
    monkeypatch.setattr(run, "run_one", real)
    digest = run.code_digest()
    monkeypatch.setattr(run, "code_digest", lambda: "other")
    assert run.calibrate(tmp_path, True) == 5
    monkeypatch.setattr(run, "code_digest", lambda: digest)
    capsys.readouterr()
    assert run.calibrate(tmp_path, True) == 0
    out = capsys.readouterr().out
    assert "10 runs done, 38 to go" in out and "GATE (all four together, at least 30 pp): PASS" in out
    runs = run.Ledger(tmp_path / "ledger.jsonl").runs()
    assert len(runs) == 48
    for r in runs:
        o = r["open"]
        assert r["close"]["passed"] == (o["arm"] != "S")
        msg = json.loads((tmp_path / o["run_id"] / "transcript.json").read_text())["messages"][0]["content"]
        pair = lessons.load()[o["quirk"]]
        assert (pair.old in msg, pair.correction in msg) == (o["arm"] == "S", o["arm"] == "correct")
        assert ("## Notes" in msg) == (o["arm"] != "N")


def test_no_key_and_cap(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert run.calibrate(tmp_path, False) == 2
    led = run.Ledger(tmp_path / "ledger.jsonl")
    led.open({"run_id": "x", "model": run.MODEL, "token_cap": 1, "kind": "other"})
    led.close("x", {"cost_usd": 20.0, "passed": True})
    assert run.calibrate(tmp_path, False, model=run.FakeModel([])) == 3
    assert len(led.runs()) == 1


def test_key_never_recorded(tmp_path, monkeypatch, capsys):
    """A rejected key stops the schedule after one run and appears nowhere."""
    secret = "not-a-real-key-1234567890"

    class Rejected(run.AnthropicModel):
        def complete(self, *a):
            raise run.ProviderError("HTTP 401", fatal=True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    monkeypatch.setattr(run, "AnthropicModel", Rejected)
    assert run.calibrate(tmp_path, False) == 4
    assert len(run.Ledger(tmp_path / "ledger.jsonl").runs()) == 1
    io = capsys.readouterr()
    blob = io.out + io.err + "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert secret not in blob
