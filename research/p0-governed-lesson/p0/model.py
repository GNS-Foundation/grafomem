"""Model clients. AnthropicModel uses only urllib; FakeModel replays a script for offline tests.

Both return the Messages API response shape: {"content": [...], "stop_reason": str, "usage": {...}}.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
MAX_TOKENS_PER_RESPONSE = 8000


class ProviderError(RuntimeError):
    """The provider failed after retries. The run is infra-failed, not a task failure.
    `fatal` marks errors that no retry or later run can fix (bad key, no permission)."""

    def __init__(self, msg: str, fatal: bool = False):
        super().__init__(msg)
        self.fatal = fatal


FATAL_HTTP = (400, 401, 403, 404)


class AnthropicModel:
    def __init__(self, model: str, api_key: str, url: str = API_URL, retries: int = 5):
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is empty")
        self.model, self._key, self.url, self.retries = model, api_key, url, retries

    def __repr__(self) -> str:  # never show the key
        return f"AnthropicModel({self.model!r})"

    def complete(self, system: str, messages: list, tools: list) -> dict:
        body = json.dumps({"model": self.model, "max_tokens": MAX_TOKENS_PER_RESPONSE,
                           "system": system, "messages": messages, "tools": tools}).encode()
        headers = {"content-type": "application/json", "x-api-key": self._key,
                   "anthropic-version": API_VERSION}
        last = None
        for attempt in range(self.retries):
            req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {e.read()[:300]!r}"
                if e.code not in (408, 429, 500, 502, 503, 504, 529):
                    raise ProviderError(last, fatal=e.code in FATAL_HTTP) from None
            except (urllib.error.URLError, TimeoutError) as e:
                last = f"{type(e).__name__}: {e}"
            time.sleep(min(60, 2 ** attempt * 2))
        raise ProviderError(f"gave up after {self.retries} attempts: {last}")


class FakeModel:
    """Replays a list of steps. Each step is either a dict response, or a callable
    (messages) -> response, so a test can react to tool results."""

    model = "fake"

    def __init__(self, steps: list, usage_per_call: dict | None = None):
        self.steps = list(steps)
        self.usage = usage_per_call or {"input_tokens": 1000, "output_tokens": 200}
        self.calls: list[list] = []

    def complete(self, system, messages, tools):
        self.calls.append(json.loads(json.dumps(messages)))
        step = self.steps.pop(0) if self.steps else {"stop_reason": "end_turn", "content": [{"type": "text", "text": "DONE"}]}
        resp = step(messages) if callable(step) else step
        resp = {"usage": dict(self.usage), **resp}
        return resp


def tool_use(name: str, input: dict, id: str) -> dict:
    return {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": id, "name": name, "input": input}]}
