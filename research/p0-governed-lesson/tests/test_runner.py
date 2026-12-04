"""Runner tests. No network beyond 127.0.0.1, no API key, no spend: the model is either a
scripted FakeModel or the real urllib client pointed at a local stub of the Messages API."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from p0 import context
from p0.agent import TOKEN_CAP, TURN_LIMIT, run_task
from p0.mockapi import MockServer
from p0.model import AnthropicModel, FakeModel, ProviderError, tool_use
from p0.pricing import request_cost_usd, worst_case_run_usd
from p0.records import BudgetExhausted, Ledger
from p0.reference import source
from p0.spec import generate
from p0.tools import SANDBOX, Workspace

TASKS = {t.task_id: t for t in generate()}
SOFT = TASKS["soft_delete-00-formation"]


def writes(kind, spec=SOFT):
    return FakeModel([
        tool_use("write_file", {"path": "solution.py", "content": source(spec, kind)}, "a"),
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
    ])


def closes(ledger):
    return [e for e in ledger.events() if e["event"] == "close"]


# ---------------------------------------------------------------- outcomes

def test_aware_solution_passes_and_is_recorded(tmp_path):
    led = Ledger(tmp_path / "ledger.jsonl")
    r = run_task(SOFT, "A0", 1, writes("aware"), led, tmp_path)
    assert r.passed is True and r.stop == "end_turn" and r.turns == 2
    ev = led.events()
    assert [e["event"] for e in ev] == ["open", "close"]
    o = ev[0]
    for k in ("run_id", "task_id", "arm", "rep", "model", "corpus_digest", "runner_digest",
              "context_sha256", "receipt", "started_utc", "turn_limit", "token_cap"):
        assert k in o, k
    assert (tmp_path / r.run_id / "transcript.json").exists()


def test_naive_solution_fails(tmp_path):
    r = run_task(SOFT, "A0", 1, writes("naive"), Ledger(tmp_path / "l.jsonl"), tmp_path)
    assert r.passed is False and "expected" in r.reason


def test_no_solution_fails(tmp_path):
    m = FakeModel([{"stop_reason": "end_turn", "content": [{"type": "text", "text": "I give up"}]}])
    r = run_task(SOFT, "A0", 1, m, Ledger(tmp_path / "l.jsonl"), tmp_path)
    assert r.passed is False and r.reason == "no solution.py"


# ---------------------------------------------------------------- limits

def test_turn_limit_counts_as_failure_even_with_a_passing_solution(tmp_path):
    steps = [tool_use("write_file", {"path": "solution.py", "content": source(SOFT, "aware")}, "w")]
    steps += [tool_use("run_python", {"code": "print(1)"}, f"r{i}") for i in range(30)]
    r = run_task(SOFT, "A0", 1, FakeModel(steps), Ledger(tmp_path / "l.jsonl"), tmp_path)
    assert r.stop == "turn_limit" and r.turns == TURN_LIMIT and r.passed is False
    assert "hidden check on the partial solution: pass" in r.reason


def test_token_cap(tmp_path):
    steps = [tool_use("run_python", {"code": "print(1)"}, f"r{i}") for i in range(10)]
    m = FakeModel(steps, usage_per_call={"input_tokens": 25_000, "output_tokens": 1_000})
    r = run_task(SOFT, "A0", 1, m, Ledger(tmp_path / "l.jsonl"), tmp_path)
    assert r.stop == "token_cap" and r.turns == 3 and r.billed_tokens > TOKEN_CAP and r.passed is False


# ---------------------------------------------------------------- budget and unobserved runs

class _Named(FakeModel):
    model = "claude-sonnet-5-5"


def _seed_spend(ledger, usd):
    ledger.open({"run_id": "x", "model": "claude-sonnet-5-5", "token_cap": TOKEN_CAP})
    ledger.close("x", {"cost_usd": usd})


def test_budget_refuses_at_cap_without_opening(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    _seed_spend(led, 500.0)
    n = len(led.events())
    with pytest.raises(BudgetExhausted):
        run_task(SOFT, "A0", 1, writes("aware"), led, tmp_path)
    assert len(led.events()) == n


def test_budget_probe_just_under_cap_runs(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    _seed_spend(led, 499.0)
    assert run_task(SOFT, "A0", 1, writes("aware"), led, tmp_path).passed is True


def test_crash_leaves_run_not_observed_and_counted_at_worst_case(tmp_path):
    def boom(messages):
        raise RuntimeError("harness crashed mid-run")
    led = Ledger(tmp_path / "l.jsonl")
    with pytest.raises(RuntimeError):
        run_task(SOFT, "A0", 1, _Named([boom]), led, tmp_path)
    runs = led.runs()
    assert len(runs) == 1 and runs[0]["close"] is None
    assert led.spend_eur() == pytest.approx(worst_case_run_usd("claude-sonnet-5-5", TOKEN_CAP))


def test_provider_error_is_closed_as_infra_not_scored(tmp_path):
    def fail(messages):
        raise ProviderError("HTTP 529 overloaded")
    led = Ledger(tmp_path / "l.jsonl")
    r = run_task(SOFT, "A0", 1, FakeModel([fail]), led, tmp_path)
    assert r.stop == "provider_error" and r.passed is None
    assert closes(led)[0]["passed"] is None


# ---------------------------------------------------------------- context channel

def test_a0_adds_nothing_and_other_arms_are_not_silently_a0(tmp_path):
    m = writes("aware")
    run_task(SOFT, "A0", 1, m, Ledger(tmp_path / "l.jsonl"), tmp_path)
    first = m.calls[0][0]["content"]
    assert context.NOTES_HEADING.strip() not in first
    assert context.NOTES_HEADING.strip() in context.compose("prompt", "some note")  # probe: the check can see it
    for arm in ("A1", "A2", "A3", "A4", "oracle"):
        with pytest.raises(NotImplementedError):
            context.provider(arm)


def test_prompt_given_to_model_has_live_dev_url(tmp_path):
    m = writes("aware")
    run_task(SOFT, "A0", 1, m, Ledger(tmp_path / "l.jsonl"), tmp_path)
    first = m.calls[0][0]["content"]
    assert "{BASE_URL}" not in first and "http://127.0.0.1:" in first


# ---------------------------------------------------------------- sandbox and workspace

NET = "import socket\ntry:\n    socket.create_connection(('192.0.2.1', 80), timeout=1)\nexcept Exception as e:\n    print(type(e).__name__, e)\n"


def test_sandbox_blocks_non_loopback(tmp_path):
    out, _ = Workspace(tmp_path).call("run_python", {"code": NET})
    assert "P0 sandbox" in out


def test_sandbox_probe_without_wrapper_message_absent(tmp_path):
    p = tmp_path / "n.py"
    p.write_text(NET)
    r = subprocess.run([sys.executable, "-I", str(p)], capture_output=True, text=True, timeout=30)
    assert "P0 sandbox" not in r.stdout  # so the previous test's pass is due to the wrapper


def test_sandbox_allows_the_local_dev_api(tmp_path):
    with MockServer(SOFT, "dev") as s:
        code = f"import urllib.request\nprint(urllib.request.urlopen('{s.base_url}/v1/{SOFT.noun}').status)"
        out, err = Workspace(tmp_path).call("run_python", {"code": code})
    assert not err and "200" in out


def test_write_file_cannot_escape(tmp_path):
    out, err = Workspace(tmp_path / "w").call("write_file", {"path": "../escape.py", "content": "x"})
    assert err and not (tmp_path / "escape.py").exists()


# ---------------------------------------------------------------- real client against a local stub API

class _Stub(BaseHTTPRequestHandler):
    script: list = []
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Stub.seen.append({"key": self.headers.get("x-api-key"), "version": self.headers.get("anthropic-version"),
                           "model": body["model"], "tools": [t["name"] for t in body["tools"]]})
        status, payload = _Stub.script.pop(0)
        out = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def test_real_client_end_to_end_with_retry_and_no_key_leak(tmp_path, monkeypatch):
    monkeypatch.setattr("p0.model.time.sleep", lambda s: None)
    key = "sk-test-NOT-A-REAL-KEY-7f3a"
    use = {"input_tokens": 1200, "output_tokens": 300}
    _Stub.seen = []
    _Stub.script = [
        (529, {"type": "error", "error": {"type": "overloaded_error"}}),
        (200, {"usage": use, **tool_use("write_file", {"path": "solution.py", "content": source(SOFT, "aware")}, "w")}),
        (200, {"usage": use, "stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]}),
    ]
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        m = AnthropicModel("claude-sonnet-5-5", key, url=f"http://127.0.0.1:{srv.server_address[1]}/v1/messages")
        led = Ledger(tmp_path / "l.jsonl")
        r = run_task(SOFT, "A0", 1, m, led, tmp_path)
    finally:
        srv.shutdown()
    assert r.passed is True and r.turns == 2
    assert len(_Stub.seen) == 3 and all(s["key"] == key and s["version"] == "2023-06-01" for s in _Stub.seen)
    assert _Stub.seen[0]["tools"] == ["write_file", "run_python"]
    assert r.cost_usd == pytest.approx(2 * request_cost_usd("claude-sonnet-5-5", use))
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert key not in p.read_text(errors="ignore"), p
    assert key not in repr(m)


def test_real_client_gives_up_as_provider_error(monkeypatch):
    monkeypatch.setattr("p0.model.time.sleep", lambda s: None)
    _Stub.script = [(529, {"error": "x"})] * 3
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        m = AnthropicModel("claude-sonnet-5-5", "k", url=f"http://127.0.0.1:{srv.server_address[1]}/v1/messages", retries=3)
        with pytest.raises(ProviderError):
            m.complete("s", [{"role": "user", "content": "hi"}], [])
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- pricing

def test_prices():
    assert request_cost_usd("claude-sonnet-5-5", {"input_tokens": 1_000_000}) == pytest.approx(2.0)
    assert request_cost_usd("claude-sonnet-5-5", {"output_tokens": 1_000_000}) == pytest.approx(10.0)
    assert request_cost_usd("claude-haiku-5-5", {"input_tokens": 1_000_000 // 10}) == pytest.approx(0.01)
    with pytest.raises(ValueError):
        request_cost_usd("claude-haiku-5-5", {"input_tokens": 100_001})
    with pytest.raises(KeyError):
        request_cost_usd("some-other-model", {"input_tokens": 1})


def test_dry_run_cli(tmp_path):
    from p0.run import main, run_schedule
    assert main(["formation", "--out", str(tmp_path), "--dry-run"]) == 0
    led = Ledger(tmp_path / "ledger.jsonl")
    cl = closes(led)
    assert len(cl) == 6 and all(c["passed"] is True for c in cl)
    assert len(list(tmp_path.glob("schedule-*.json"))) == 1


# ---------------------------------------------------------------- Amendment 1 fixes

def test_run_python_can_import_solution_from_the_workdir(tmp_path):
    ws = Workspace(tmp_path)
    ws.call("write_file", {"path": "solution.py", "content": "X = 42\n"})
    out, err = ws.call("run_python", {"code": "import solution; print(solution.X)"})
    assert not err and "42" in out, out


def test_open_record_has_prompt_hash(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    run_task(SOFT, "A0", 1, writes("aware"), led, tmp_path)
    o = led.events()[0]
    assert len(o["prompt_sha256"]) == 64 and o["prompt_sha256"] != o["context_sha256"]


def _raising(fatal):
    def step(messages):
        raise ProviderError("HTTP 401: invalid x-api-key" if fatal else "HTTP 529 overloaded", fatal=fatal)
    class M(FakeModel):
        model = "claude-sonnet-5-5"
        def complete(self, s, m, t):
            return step(m)
    return M([])


def test_fatal_provider_error_stops_the_schedule(tmp_path):
    from p0.run import run_schedule
    rc = run_schedule("formation", tmp_path, "claude-sonnet-5-5", False, 1, model_factory=lambda: _raising(True))
    assert rc == 4 and len(Ledger(tmp_path / "ledger.jsonl").runs()) == 1


def test_non_fatal_provider_error_does_not_stop_the_schedule(tmp_path):
    from p0.run import run_schedule
    rc = run_schedule("formation", tmp_path, "claude-sonnet-5-5", False, 1, model_factory=lambda: _raising(False))
    assert rc == 0 and len(Ledger(tmp_path / "ledger.jsonl").runs()) == 6


def test_real_client_marks_401_fatal(monkeypatch):
    monkeypatch.setattr("p0.model.time.sleep", lambda s: None)
    _Stub.script = [(401, {"type": "error", "error": {"type": "authentication_error"}})]
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        m = AnthropicModel("claude-sonnet-5-5", "k", url=f"http://127.0.0.1:{srv.server_address[1]}/v1/messages")
        with pytest.raises(ProviderError) as e:
            m.complete("s", [{"role": "user", "content": "hi"}], [])
    finally:
        srv.shutdown()
    assert e.value.fatal is True


def test_a0_estimate_dry_run_covers_the_30_heldout_tasks(tmp_path):
    from p0.run import main
    assert main(["a0-estimate", "--out", str(tmp_path), "--dry-run"]) == 0
    cl = closes(Ledger(tmp_path / "ledger.jsonl"))
    assert len(cl) == 30 and all(c["passed"] is True for c in cl)
