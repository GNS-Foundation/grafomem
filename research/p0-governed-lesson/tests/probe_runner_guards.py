"""Probe: break each runner guard in a scratch copy and confirm its test goes red, each in its own copy.
Run from research/p0-governed-lesson:  python tests/probe_runner_guards.py
Not collected by pytest (file name does not start with test_)."""
import pathlib, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

SRC = pathlib.Path(__file__).resolve().parent.parent
TESTS = ["tests/test_runner.py", "tests/test_calibration.py", "tests/test_mainrun.py"]


def scratch() -> pathlib.Path:
    """A copy with the same depth as the repository, because p0/store.py finds ../../src."""
    top = pathlib.Path(tempfile.mkdtemp())
    root = top / "research" / "p0-governed-lesson"
    shutil.copytree(SRC, root, ignore=shutil.ignore_patterns('__pycache__', 'runs'))
    (top / "src").symlink_to(SRC.parents[1] / "src")
    return root


def pytest_in(root, *args):
    return subprocess.run([sys.executable, "-m", "pytest", *TESTS, "-q", "-p", "no:cacheprovider", *args],
                          capture_output=True, text=True, cwd=root)


M = [
 ("sandbox wrapper off", "p0/tools.py", 'str(SANDBOX), str(snip)', 'str(snip)', "test_sandbox_blocks_non_loopback"),
 ("turn limit off", "p0/agent.py", "if turns >= turn_limit:", "if False:", "test_turn_limit_counts"),
 ("token cap off", "p0/agent.py", "if billed_tokens(usage_tot) > token_cap:", "if False:", "test_token_cap"),
 ("budget check off", "p0/agent.py", "    ledger.check_budget()\n", "", "test_budget_refuses"),
 ("unclosed counted as zero", "p0/records.py", "usd += worst_case_run_usd(", "usd += 0*worst_case_run_usd(", "test_crash_leaves"),
 ("key written to record", "p0/agent.py", '"model": model_id,', '"model": model_id, "k": getattr(model, "_key", ""),', "test_real_client_end_to_end"),
 ("turn-limit scored as pass", "p0/agent.py", 'passed, reason = False, f"{stop} (counts', 'passed, reason = o.passed, f"{stop} (counts', "test_turn_limit_counts"),
 ("path escape allowed", "p0/tools.py", 'raise ValueError("path escapes the working directory")', 'pass', "test_write_file_cannot_escape"),
 ("context leaks into A0", "p0/context.py", 'return None, {"arm": self.arm', 'return "hint", {"arm": self.arm', "test_a0_adds_nothing"),
 ("sandbox import path not restored", "p0/_sandbox.py", "    sys.path.insert(0, os.getcwd())", "    pass", "test_run_python_can_import_solution"),
 ("fatal provider error ignored", "p0/run.py", "        if r.fatal:", "        if False:", "test_fatal_provider_error_stops"),
 ("401 not marked fatal", "p0/model.py", "fatal=e.code in FATAL_HTTP", "fatal=False", "test_real_client_marks_401_fatal"),
 ("lesson delivered outside its scope", "p0/lessons.py", "if x.scope == spec.family)", "if x.quirk_id == spec.quirk)", "test_lesson_and_sham_only_inside_scope"),
 ("edited lesson accepted", "p0/lessons.py", 'if sign.get("text_sha256") != text_sha256(e["statement"], e["sham"]):', "if False:", "test_edited_text"),
 ("unsigned lesson accepted", "p0/lessons.py", 'if not sign.get("by") or not sign.get("date"):', "if False:", "test_unsigned"),
 ("oracle sends the sham", "p0/context.py", "return lesson.statement, {", "return lesson.sham, {", "test_oracle_prompt_carries_the_lesson"),
 ("gate decided per quirk", "p0/calibrate.py", 'return "PASS" if rates(scored).ok', 'return "PASS" if all(rates(scored, q).ok for q in QUIRKS)', "test_gate_is_pooled"),
 ("verdict on partial data", "p0/calibrate.py", 'return "INCOMPLETE"\n', "pass\n", "test_no_verdict_on_partial"),
 ("rerun adds extra reps", "p0/run.py", "not in done]", "is not None]", "test_calibrate_resumes"),
 ("estimate counted as calibration", "p0/cells.py", 'o.get("kind") != kind or ', "", "test_estimate_runs_never_count"),
 ("governed lesson loaded out of scope", "p0/store.py", 'if m.metadata["scope"] == family), None)', 'if True), None)', "test_lesson_and_sham_only_inside_scope"),
 ("tombstone supplied to the model", "p0/store.py", 'if m.metadata["kind"] == "tombstone":', "if False:", "test_a4_prompt_is_the_a0_prompt"),
 ("leaky tombstone not caught", "p0/leakage.py", '"store": sum(carries_text(lesson, t) for t in retrievable)', '"store": 0', "test_leaky_tombstone"),
 ("revocation does nothing", "p0/store.py", "        self.refs[lesson.lesson_id] = self.backend.supersede(\n            old, ", "        self.refs[lesson.lesson_id] = (lambda *a: old)(\n            old, ", "test_a4_prompt_is_the_a0_prompt"),
 ("preflight ignored", "p0/run.py", "        if problems:", "        if False:", "test_failed_preflight"),
 ("retry_ms counted in K2 and K3", "p0/mainrun.py", "rates = task_rates(scored, PRIMARY)", "rates = task_rates(scored, PRIMARY + APART)", "test_retry_ms_never_moves"),
 ("results on partial data", "p0/mainrun.py", "if set(scored) != want:", "if False:", "test_main_no_results_on_partial"),
 ("leak in a transcript missed", "p0/mainrun.py", "if carried or NOTES_HEADING in msg or", "if", "test_report_finds_a_leak"),
 ("stale retrieval accepted", "p0/retrieval.py", 'if row["query_sha256"] != _sha(render(spec)):', "if False:", "test_stale_retrieval"),
]


def probe(m) -> bool:
    name, f, old, new, test = m
    root = scratch()
    p = root / f
    orig = p.read_text()
    assert old in orig, (name, old)
    p.write_text(orig.replace(old, new, 1))
    r = pytest_in(root, "-k", test)
    shutil.rmtree(root.parents[1])
    red = r.returncode == 1  # 1 = tests ran and failed; anything else (such as none selected) proves nothing
    print(("RED  (caught)" if red else f"GREEN (MISSED, pytest exit {r.returncode})"), "-", name, flush=True)
    return red


with ThreadPoolExecutor(4) as ex:
    caught = list(ex.map(probe, M))
print(f"{sum(caught)} of {len(M)} caught")
r = pytest_in(scratch())
print("unbroken copy:", r.stdout.strip().splitlines()[-1])
sys.exit(0 if all(caught) and r.returncode == 0 else 1)
