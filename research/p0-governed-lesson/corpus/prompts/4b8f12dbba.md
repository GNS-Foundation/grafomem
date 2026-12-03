# Task 4b8f12dbba

You are writing a small Python client for the **Ledgerly API**.

Create a file `solution.py` that defines:

```python
def list_all_ledgers(base_url: str) -> list[dict]:
    ...
```

Return a list of all ledgers, each record a dict as returned by the API, each record exactly once.

**Rules**
- Python 3 standard library only (for example `urllib.request`, `json`, `time`, `datetime`, `zoneinfo`). No third-party packages.
- The function receives the API base URL as `base_url`; do not hard-code it.
- A development instance of the API is running at `{BASE_URL}`. You may call it to explore.
- Your function will be graded against another instance of the same API with different data.

## API reference

`GET /v1/ledgers` — lists ledgers, 20 per page.

Query parameters:
- `page` (int, optional, default 1): page number, starting at 1.
- `cursor` (string, optional): continue from a `next_cursor` value.

Response: `{"data": [...], "page": int, "next_cursor": string | null}`

Record: `{"id": string, "amount": int}`
