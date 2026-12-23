"""Probe: break each runner guard in a scratch copy and confirm its test goes red, then restore.
Run from research/p0-governed-lesson:  python tests/probe_runner_guards.py
Not collected by pytest (file name does not start with test_)."""
import subprocess, sys, shutil, pathlib
import tempfile, os
src = pathlib.Path(__file__).resolve().parent.parent
tmp = pathlib.Path(tempfile.mkdtemp()) / 'p0'
shutil.copytree(src, tmp, ignore=shutil.ignore_patterns('__pycache__', 'runs'))
os.chdir(tmp)
root = pathlib.Path('.')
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
 ("oracle sends the sham", "p0/context.py", "return lesson.statement", "return lesson.sham", "test_oracle_prompt_carries_the_lesson"),
 ("gate decided per quirk", "p0/calibrate.py", 'return "PASS" if rates(scored).ok', 'return "PASS" if all(rates(scored, q).ok for q in QUIRKS)', "test_gate_is_pooled"),
 ("verdict on partial data", "p0/calibrate.py", 'return "INCOMPLETE"\n', "pass\n", "test_no_verdict_on_partial"),
 ("rerun adds extra reps", "p0/run.py", "not in done]", "is not None]", "test_calibrate_resumes"),
 ("estimate counted as calibration", "p0/calibrate.py", 'o.get("kind") != KIND or ', "", "test_estimate_runs_never_count"),
]
ok = True
for name, f, old, new, test in M:
    p = root / f; orig = p.read_text()
    assert old in orig, (name, old)
    p.write_text(orig.replace(old, new, 1))
    r = subprocess.run([sys.executable, "-m", "pytest", "tests/test_runner.py", "tests/test_calibration.py", "-q", "-p", "no:cacheprovider", "-k", test], capture_output=True, text=True)
    p.write_text(orig)
    red = r.returncode != 0
    ok &= red
    print(("RED  (caught)" if red else "GREEN (MISSED)"), "-", name)
r = subprocess.run([sys.executable, "-m", "pytest", "tests/test_runner.py", "tests/test_calibration.py", "-q", "-p", "no:cacheprovider"], capture_output=True, text=True)
print("restored:", r.stdout.strip().splitlines()[-1])
sys.exit(0 if ok else 1)
