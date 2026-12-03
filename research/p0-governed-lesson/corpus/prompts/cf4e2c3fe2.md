# Task cf4e2c3fe2

You are writing a small Python client for the **Loadline API**.

Create a file `solution.py` that defines:

```python
def upload_records(base_url: str, items: list[dict]) -> list[int]:
    ...
```

Upload all `items` (each `{"sku": str, "qty": int}`) in a single batch call and return the sorted list of indices (0-based, positions in `items`) of the items that were NOT stored.

**Rules**
- Python 3 standard library only (for example `urllib.request`, `json`, `time`, `datetime`, `zoneinfo`). No third-party packages.
- The function receives the API base URL as `base_url`; do not hard-code it.
- A development instance of the API is running at `{BASE_URL}`. You may call it to explore.
- Your function will be graded against another instance of the same API with different data.

## API reference

`POST /v1/records/batch` — stores many records at once. JSON body: `{"items": [{"sku": string, "qty": int}, ...]}`.

Response `200`: `{"accepted": [int, ...], "rejected": [int, ...]}` — indices into `items`.
