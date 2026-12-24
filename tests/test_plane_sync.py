"""The PR -> Plane card rules (.github/scripts/plane_sync.py), against an in-memory board."""
import importlib.util
import json
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "plane_sync.py"
spec = importlib.util.spec_from_file_location("plane_sync", SCRIPT)
plane_sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plane_sync)

GROUPS = {"Backlog": "backlog", "Todo": "unstarted", "In Progress": "started",
          "In Review": "started", "Done": "completed", "Cancelled": "cancelled"}


class Board:
    """Answers the four Plane calls the script makes, for one card, GRAFO-3."""

    def __init__(self, state, without=()):
        self.state = state
        self.links = []
        self.states = [{"id": n, "name": n, "group": g}
                       for n, g in GROUPS.items() if n not in without]

    def call(self, _plane, method, path, body=None):
        if path.startswith("/work-items/"):
            if path != "/work-items/GRAFO-3/":
                raise urllib.error.HTTPError(path, 404, "not found", {}, None)
            return {"id": "item", "project": "proj", "state": self.state}
        if path.endswith("/states/"):
            return {"results": self.states}
        if path.endswith("/links/"):
            if method == "POST":
                self.links.append(body)
            return {"results": self.links}
        assert (method, path) == ("PATCH", "/projects/proj/work-items/item/")
        self.state = body["state"]
        return {}


@pytest.fixture
def run(monkeypatch, tmp_path):
    def _run(board, action, title="[GRAFO-3] signer", **pr):
        event = {"action": action, "pull_request": {
            "title": title, "state": "open", "draft": False, "merged": False, "number": 7,
            "html_url": "https://github.com/o/r/pull/7", **pr}}
        path = tmp_path / "event.json"
        path.write_text(json.dumps(event))
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
        for name, value in {"PLANE_URL": "https://plane.test", "PLANE_WORKSPACE": "w",
                            "PLANE_PROJECT": "GRAFO", "PLANE_API_KEY": "k"}.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(plane_sync.Plane, "call",
                            lambda self, *args: board.call(self, *args))
        return plane_sync.main()
    return _run


MERGED = {"state": "closed", "merged": True}
CLOSED = {"state": "closed"}
REVERT = 'Revert "[GRAFO-3] signer"'


@pytest.mark.parametrize("start, action, pr, end", [
    ("Todo", "opened", {"draft": True}, "In Progress"),
    ("Backlog", "opened", {}, "In Review"),
    ("In Progress", "ready_for_review", {}, "In Review"),
    ("In Review", "converted_to_draft", {"draft": True}, "In Progress"),
    ("In Review", "closed", MERGED, "Done"),
    ("In Review", "closed", CLOSED, "In Progress"),
    # finished cards do not move because a PR opens or is abandoned
    ("Done", "opened", {}, "Done"),
    ("Cancelled", "edited", {}, "Cancelled"),
    ("Done", "closed", CLOSED, "Done"),
    # a revert counts only once it is merged
    ("Done", "opened", {"title": REVERT}, "Done"),
    ("Done", "closed", {"title": REVERT, **CLOSED}, "Done"),
    ("Done", "closed", {"title": REVERT, **MERGED}, "In Progress"),
    ("Todo", "closed", {"title": REVERT, **MERGED}, "Todo"),
    # no bracketed id of this project: nothing happens
    ("Todo", "closed", {"title": "GRAFO-3 signer", **MERGED}, "Todo"),
    ("Todo", "closed", {"title": "[OTHER-3] signer", **MERGED}, "Todo"),
])
def test_card_moves(run, start, action, pr, end):
    board = Board(start)
    assert run(board, action, **pr) == 0
    assert board.state == end


def test_board_without_in_review_uses_in_progress(run):
    board = Board("Todo", without=("In Review",))
    assert run(board, "ready_for_review") == 0
    assert board.state == "In Progress"


def test_pr_is_linked_once(run):
    board = Board("Todo")
    run(board, "opened", draft=True)
    run(board, "ready_for_review")
    assert board.links == [{"url": "https://github.com/o/r/pull/7", "title": "PR #7"}]


def test_unknown_card_fails_but_the_others_still_move(run, capsys):
    board = Board("Todo")
    assert run(board, "opened", title="[GRAFO-99][GRAFO-3] signer") == 1
    assert board.state == "In Review"
    assert "GRAFO-99: no such card" in capsys.readouterr().out


def test_off_until_configured(run, monkeypatch, capsys):
    for name in plane_sync.SETTINGS:
        monkeypatch.delenv(name, raising=False)
    assert plane_sync.main() == 0
    assert "Plane sync is off" in capsys.readouterr().out
