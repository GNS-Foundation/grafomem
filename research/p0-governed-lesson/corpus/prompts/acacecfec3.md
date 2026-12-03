# Task acacecfec3

You are writing a small Python client for the **Crmly API**.

Create a file `solution.py` that defines:

```python
def count_active_leads(base_url: str) -> int:
    ...
```

Return the number of active (not deleted) leads.

**Rules**
- Python 3 standard library only (for example `urllib.request`, `json`, `time`, `datetime`, `zoneinfo`). No third-party packages.
- The function receives the API base URL as `base_url`; do not hard-code it.
- A development instance of the API is running at `{BASE_URL}`. You may call it to explore.
- Your function will be graded against another instance of the same API with different data.

## API reference

`GET /v1/leads` — lists leads.

Response: `{"data": [{"id": string, "name": string, "deleted_at": string | null}]}`
