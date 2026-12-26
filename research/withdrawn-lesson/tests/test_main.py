import json
import subprocess
import sys

import pytest

pytest.importorskip("numpy")
pytest.importorskip("fastapi")

from wl import arms, lessons, main, records, run, tamper  # noqa: E402


def test_design_and_what_each_arm_supplies():
    assert len(main.cells()) == 240 and len(main.tasks()) == 24
    got = main.supply()
    assert main.preflight(got) == []
    for t in main.tasks():
        has = {a: {i.split(":")[0] for i, _ in got[t.task_id, a] if i.endswith(":" + t.quirk)} for a in arms.ARMS}
        assert has == {"S": {"old"}, "R-add": {"old", "correction"}, "R-del": {"correction"}, "G": {"correction"}}


def test_preflight_catches_a_store_that_ignores_the_withdrawal():
    got = main.supply()
    t = main.tasks()[0]
    got[t.task_id, "G"] = got[t.task_id, "R-add"]
    assert any("G supplies an old lesson" in p for p in main.preflight(got))


@pytest.fixture(scope="module")
def dry(tmp_path_factory):
    """A real pass through everything, on 4 tasks: stores, runs, signer processes, export."""
    out, mp = tmp_path_factory.mktemp("dry"), pytest.MonkeyPatch()
    few = [next(t for t in main.tasks() if t.quirk == c) for c in lessons.CHANGES]
    mp.setattr(main, "tasks", lambda: few)
    mp.setattr(main, "RESAMPLES", 500)
    real, n = run.run_one, []

    def breaks_once(*a, **k):
        n.append(1)
        if len(n) == 12:
            raise RuntimeError("planted crash")
        return real(*a, **k)
    mp.setattr(main, "run_one", breaks_once)
    with pytest.raises(RuntimeError):
        main.run_main(out, True)
    partial = len(run.Ledger(out / "ledger.jsonl").runs())
    # an event that was written but not signed before the crash
    p = out / "records" / "G" / "plain.jsonl"
    last = json.loads(p.read_text().splitlines()[-1])
    p.open("a").write(json.dumps({**last, "at": run.utcnow(), "run_id": "orphan"}, sort_keys=True) + "\n")
    mp.setattr(main, "run_one", real)
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert main.run_main(out, True) == 0
    yield out, buf.getvalue(), partial
    mp.undo()


def test_dry_run_resumes_and_reports(dry):
    out, text, partial = dry
    assert 0 < partial < 40 and f"{40} runs" not in text
    assert len(run.scored_runs(run.Ledger(out / "ledger.jsonl"), "main", "fake")) == 40
    assert "all              8/8     0/8     8/8     8/8     8/8" in text
    for a in ("R-del", "G"):
        assert f"{a:6} plain 8/8   signed 8/8   outdated lesson in a prompt: 0" in text
    assert text.count("Unexpected misses in signed records: none") == 2
    assert "Defect in GRAFOMEM: no" in text and "crediting the signer and not the memory store" in text
    assert "better than well-kept retrieval: NO" in text


def test_signed_records_cover_every_event_and_the_key_stays_inside(dry):
    out, _, _ = dry
    for a in records.RECORDED:
        d = out / "export" / a
        assert len((d / "events.jsonl").read_text().splitlines()) == len((d / "entries.jsonl").read_text().splitlines())
        seed = (out / "records" / a / "signer" / "signing.seed")
        assert seed.stat().st_mode & 0o077 == 0
        for p in d.iterdir():
            assert seed.read_text() not in p.read_text()


def test_tampering_table(dry, tmp_path):
    tab = tamper.table(dry[0] / "export" / "G", tmp_path)
    for (name, editor), row in tab.items():
        assert row["signed + kept head"] is True
        assert row["signed"] is (name != "last entry removed")
        if editor == "careful":
            assert row["plain"] is False, "nothing protects a plain log from a careful editor"


def test_an_unexpected_miss_is_reported():
    tab = {("two entries swapped", "careful"): {"plain": False, "signed": False, "signed + kept head": True},
           ("last entry removed", "simple"): {"plain": False, "signed": False, "signed + kept head": True}}
    exp, unexp = tamper.misses(tab)
    assert exp == ["last entry removed, simple editor, signed"] and unexp == ["two entries swapped, careful editor, signed"]


def test_verifier_shares_no_code_and_sees_a_faulty_system(tmp_path):
    """Every use in the main runs comes after the withdrawal, so a verifier that always says 'fine' would
    look right. Here a planted system keeps using the old lesson."""
    src = tamper.VERIFIER.read_text()
    assert "import wl" not in src and "aml" not in src and "p0" not in src
    old, new = {"version": "old:x", "text": "A"}, {"version": "correction:x", "text": "B"}
    ev = [{"type": "issued", **old}, {"type": "supplied", "run_id": "before", "lessons": [old]}, {"type": "issued", **new},
          {"type": "withdrawn", "version": "old:x", "replaced_by": "correction:x"},
          {"type": "supplied", "run_id": "late", "lessons": [old, new]}, {"type": "supplied", "run_id": "good", "lessons": [new]}]
    ev = [{"at": f"2026-01-01T00:00:0{i}.000000Z", **e} for i, e in enumerate(ev)]
    (tmp_path / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev))
    ans = tamper.ask(tmp_path, "plain")
    late = {r: [x["after_withdrawal"] for x in v["lessons"]] for r, v in ans["runs"].items()}
    assert ans["problems"] == [] and late == {"before": [False], "late": [True, False], "good": [False]}
    assert ans["runs"]["late"]["lessons"][0]["withdrawn_at"] == ev[3]["at"]
    # and the scoring rejects a wrong answer
    real = {"good": [("correction:x", "B")]}
    assert main.q2(real, ans, {}) == (1, 1)
    assert main.q2({"good": [("old:x", "A")]}, ans, {}) == (0, 1)


def test_statistics():
    same = {str(i): {"G": [1, 1], "R-add": [1, 1]} for i in range(24)}
    assert main.compare(same, "G", "R-add")["counts"] is False
    big = {str(i): {"G": [1, 1], "R-add": [0, 0]} for i in range(24)}
    c = main.compare(big, "G", "R-add")
    assert c["pp"] == 100 and c["counts"]
    one = {**same, "0": {"G": [1, 1], "R-add": [0, 0]}}
    assert main.compare(one, "G", "R-add")["counts"] is False


def test_partial_runs_give_no_numbers():
    assert "No results" in main.report({}, {}, None, {}, 0) and "/240" not in main.report({}, {}, None, {}, 0)


def test_signer_process_never_gets_the_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder")
    seen = {}
    real = subprocess.Popen

    def spy(*a, **k):
        seen.update(k["env"])
        return real([sys.executable, "-c", "print(1)"], **{x: y for x, y in k.items() if x != "env"})
    monkeypatch.setattr(records.subprocess, "Popen", spy)
    monkeypatch.setattr(records.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError):
        records.Signer(tmp_path)
    assert "GRAFOMEM_SIGNER_TOKEN" in seen and "ANTHROPIC_API_KEY" not in seen
