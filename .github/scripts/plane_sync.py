#!/usr/bin/env python3
"""Move Plane cards when a pull request changes. Run by .github/workflows/plane-sync.yml.

A PR names its cards in brackets in the title, e.g. "[GRAFO-3] signer part 2".

    PR is a draft          -> In Progress
    PR is ready for review -> In Review (In Progress if the board has no such state)
    PR is merged           -> Done
    revert PR is merged    -> In Progress, if the card was completed
    PR closed, not merged  -> In Progress, if the card was started

Cards that are completed or cancelled are only ever moved by a merge or a merged revert.
Standard library only, and nothing here is specific to one repository: the board comes from
PLANE_URL, PLANE_WORKSPACE, PLANE_PROJECT and PLANE_API_KEY. Logs hold card ids and state
names, never card titles, because they are public in a public repository.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

SETTINGS = ("PLANE_URL", "PLANE_WORKSPACE", "PLANE_PROJECT", "PLANE_API_KEY")
OPEN_GROUPS = {"backlog", "unstarted", "started"}


def card_ids(title: str, project: str) -> list[str]:
    """Bracketed ids of this project's cards, in order, without repeats."""
    found = re.findall(rf"\[({re.escape(project)}-\d+)\]", title, flags=re.IGNORECASE)
    return list(dict.fromkeys(card.upper() for card in found))


def plan(action: str, pr: dict) -> tuple[list[str], set[str]] | None:
    """(state names to try in order, state groups a card may be moved from), or None."""
    revert = pr["title"].startswith('Revert "')
    if action == "closed":
        if pr.get("merged"):
            if revert:
                return ["In Progress"], {"completed"}
            return ["Done"], OPEN_GROUPS | {"cancelled"}
        return None if revert else (["In Progress"], {"started"})
    if revert or pr.get("state") != "open":
        return None
    if pr.get("draft"):
        return ["In Progress"], OPEN_GROUPS
    return ["In Review", "In Progress"], OPEN_GROUPS


class Plane:
    def __init__(self, url: str, workspace: str, key: str):
        self.base = f"{url.rstrip('/')}/api/v1/workspaces/{workspace}"
        self.key = key

    def call(self, method: str, path: str, body: dict | None = None):
        request = urllib.request.Request(
            self.base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "X-API-Key": self.key,
                "Content-Type": "application/json",
                "User-Agent": "plane-pr-sync",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    def sync(self, card: str, names: list[str], movable: set[str], pr: dict) -> str:
        item = self.call("GET", f"/work-items/{card}/")
        project = f"/projects/{item['project']}"
        states = self.call("GET", f"{project}/states/")["results"]
        work_item = f"{project}/work-items/{item['id']}"

        links = self.call("GET", f"{work_item}/links/")["results"]
        if pr["html_url"] not in {link["url"] for link in links}:
            self.call("POST", f"{work_item}/links/",
                      {"url": pr["html_url"], "title": f"PR #{pr['number']}"})

        current = next(state for state in states if state["id"] == item["state"])
        by_name = {state["name"].lower(): state for state in states}
        target = next((by_name[n.lower()] for n in names if n.lower() in by_name), None)
        if target is None:
            raise LookupError(f"the board has no state named {' or '.join(names)}")
        if current["id"] == target["id"]:
            return f"already {current['name']}"
        if current["group"] not in movable:
            return f"left in {current['name']}"
        self.call("PATCH", f"{work_item}/", {"state": target["id"]})
        return f"{current['name']} -> {target['name']}"


def main() -> int:
    missing = [name for name in SETTINGS if not os.environ.get(name)]
    if missing:
        print(f"::notice::Plane sync is off, not set: {', '.join(missing)}")
        return 0
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        event = json.load(handle)
    pr = event["pull_request"]
    cards = card_ids(pr["title"], os.environ["PLANE_PROJECT"])
    steps = plan(event["action"], pr)
    if not cards or steps is None:
        print("No card to move.")
        return 0

    plane = Plane(os.environ["PLANE_URL"], os.environ["PLANE_WORKSPACE"],
                  os.environ["PLANE_API_KEY"])
    failed = False
    for card in cards:
        try:
            print(f"{card}: {plane.sync(card, *steps, pr)}")
        except urllib.error.HTTPError as error:
            failed = True
            reason = "no such card" if error.code == 404 else f"Plane answered {error.code}"
            print(f"::error::{card}: {reason}")
        except (urllib.error.URLError, TimeoutError, LookupError) as error:
            failed = True
            print(f"::error::{card}: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
