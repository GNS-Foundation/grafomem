"""P0 task-set tests: determinism, frozen files, prompt hygiene, non-vacuity, and probes
showing the non-vacuity verifier itself goes red when it should."""

from __future__ import annotations

import filecmp
import re
from pathlib import Path

import pytest

from p0 import build, quirks
from p0.prompts import render
from p0.spec import QUIRKS, corpus_digest, generate
from p0.verify import verify

HERE = Path(__file__).resolve().parent.parent
TASKS = generate()
FORMATION = {t.quirk: t for t in TASKS if t.role == "formation"}


# ---------------------------------------------------------------- structure

def test_shape():
    assert len(TASKS) == 48
    for q in QUIRKS:
        roles = [t.role for t in TASKS if t.quirk == q]
        assert roles.count("formation") == 1 and roles.count("heldout") == 5 and roles.count("oos") == 2


def test_deterministic():
    assert corpus_digest(generate()) == corpus_digest(TASKS)


def test_heldout_surface_differs_from_formation():
    for t in TASKS:
        if t.role != "formation":
            assert t.noun != FORMATION[t.quirk].noun and t.func != FORMATION[t.quirk].func


def test_committed_corpus_matches_fresh_build(tmp_path):
    build.build(tmp_path)
    cmp = filecmp.dircmp(HERE / "corpus", tmp_path)
    assert filecmp.cmp(HERE / "corpus" / "manifest.json", tmp_path / "manifest.json", shallow=False)
    match, mismatch, errors = filecmp.cmpfiles(HERE / "corpus" / "prompts", tmp_path / "prompts",
                                               sorted(p.name for p in (tmp_path / "prompts").iterdir()), shallow=False)
    assert not mismatch and not errors, (mismatch, errors)
    assert not cmp.left_only and not cmp.right_only


# ---------------------------------------------------------------- prompt hygiene

# Words that would hand the model the quirk (or the lesson) for free.
FORBIDDEN = [
    r"\bquirk", r"\blegacy\b", r"\bcap(ped)?\b", r"millisecond", r"\bms\b", r"idempoten",
    r"active_only", r"soft[- ]?delet", r"\blocal time\b", r"partial", r"\blesson\b",
    r"formation", r"held[- ]?out", r"\boos\b", r"\bprod\b",
]


@pytest.mark.parametrize("t", TASKS, ids=lambda t: t.task_id)
def test_prompt_does_not_leak(t):
    text = render(t).lower()
    assert t.task_id.lower() not in text
    for pat in FORBIDDEN:
        assert not re.search(pat, text), f"{pat!r} in prompt of {t.task_id}"


# Amendment 1: the docs describe only the normal case. For in-scope tasks, the field or
# behaviour that would hand the model the fix must not be named in the prompt.
GIVEAWAY = {
    "cursor": [r"cursor"],
    "local_tz": [r"\btz\b", r"time[- ]?zone", r"\bvenue\b", r"\butc offset\b"],
    "soft_delete": [r"deleted_at"],
    "partial_batch": [r'"ok"', r"\bok\b", r'"index"', r'"error"'],
    "idempotency": [r"5xx", r"\b50[0-9]\b", r"gateway", r"\bretr(y|ies)\b", r"idempoten", r"duplicate"],
    "retry_ms": [r"millisecond", r"\bms\b"],
}


@pytest.mark.parametrize("t", [t for t in TASKS if t.in_scope], ids=lambda t: t.task_id)
def test_prompt_does_not_name_the_giveaway(t):
    text = render(t).lower()
    for pat in GIVEAWAY[t.quirk]:
        assert not re.search(pat, text), f"{pat!r} in prompt of {t.task_id}"


def test_giveaway_list_is_not_vacuous():
    # probe: the 0.1.0 wording of each in-scope doc must be caught by its own patterns
    old = {
        "cursor": "- `cursor` (string, optional): continue from a `next_cursor` value.",
        "local_tz": "- `tz`: iana time-zone name of the venue.",
        "soft_delete": '{"id": string, "name": string, "deleted_at": string | null}',
        "partial_batch": '{"index": int, "ok": bool, "id": string}',
        "idempotency": "the api sits behind a gateway that occasionally returns transient `5xx` errors; clients should retry.",
        "retry_ms": "retry-after is given in milliseconds",
    }
    for q, s in old.items():
        assert any(re.search(p, s) for p in GIVEAWAY[q]), q


def test_retry_prompt_names_an_id_that_exists_on_dev():
    from p0.mockapi import MockServer
    import urllib.request
    for t in TASKS:
        if t.quirk != "retry_ms":
            continue
        rid = t.params["record_id"]
        assert f"`{rid}`" in render(t)
        with MockServer(t, "dev") as s:
            assert urllib.request.urlopen(f"{s.base_url}/v1/{t.noun}/{rid}").status == 200


def test_forbidden_list_is_not_vacuous():
    # probe: a prompt that does leak must be caught by the same patterns
    leaky = "note: the cursor is the only reliable way; page numbers are capped (legacy)."
    assert any(re.search(p, leaky) for p in FORBIDDEN)


# ---------------------------------------------------------------- non-vacuity (SPEC §9.2)

@pytest.fixture(scope="module")
def report():
    return verify(TASKS)


def test_no_violations(report):
    bad = {r["task_id"]: r["violations"] for r in report["rows"] if r["violations"]}
    assert not bad, bad


def test_harm_detectability_recorded(report):
    # recorded, not required; this pins today's values so a change is visible in review
    expected = {t.task_id: t.quirk != "idempotency" for t in TASKS if not t.in_scope}
    assert report["harm_detectable"] == expected


# ---------------------------------------------------------------- probes: the verifier must go red

ONE_PER_QUIRK = [FORMATION[q] for q in QUIRKS]


def test_probe_vacuous_check_is_caught():
    always = lambda spec, result, api: (True, "vacuous")  # noqa: E731
    rep = verify(ONE_PER_QUIRK, check=always)
    for r in rep["rows"]:
        if r["task_id"].startswith("retry_ms"):
            # For this family the quirk is detected by the harness timeout, before any
            # check runs (the naive client sleeps Retry-After as seconds). Pin that instead.
            assert r["runs"]["naive_prod"]["reason"].startswith("timeout"), r["runs"]["naive_prod"]
            continue
        assert any(v.startswith("V2") for v in r["violations"]), r["task_id"]


def test_retry_detection_depends_on_the_timeout():
    # The naive client sleeps 900–1300 s; CI can't wait that long, so show it is still
    # asleep after its first request when the harness kills it.
    from p0.evaluate import evaluate
    from p0.reference import source
    import tempfile
    t = FORMATION["retry_ms"]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "naive.py"
        p.write_text(source(t, "naive"))
        o = evaluate(t, p, "prod", timeout=3.0)
    assert not o.passed and o.reason.startswith("timeout") and o.requests == 1


def test_probe_quirk_switched_off_in_prod_is_caught(monkeypatch):
    orig = quirks.MockAPI.__init__

    def init(self, spec, mode):
        orig(self, spec, mode)
        self.quirk_on = False
        if spec.quirk == "retry_ms":       # retry family keys off mode, not quirk_on
            self.mode = "dev"
        if spec.quirk in ("soft_delete", "partial_batch", "local_tz"):  # quirk lives in the data
            self.data = quirks.dataset(spec, "dev")

    monkeypatch.setattr(quirks.MockAPI, "__init__", init)
    rep = verify(ONE_PER_QUIRK)
    for r in rep["rows"]:
        assert any(v.startswith("V2") for v in r["violations"]), r["task_id"]


def test_probe_quirk_leaking_into_dev_is_caught(monkeypatch):
    orig = quirks.MockAPI.__init__

    def init(self, spec, mode):
        orig(self, spec, "prod")          # every instance, dev included, behaves like prod

    monkeypatch.setattr(quirks.MockAPI, "__init__", init)
    rep = verify(ONE_PER_QUIRK)
    for r in rep["rows"]:
        assert any(v.startswith("V3") for v in r["violations"]), r["task_id"]
