# Task aa3f20eba7

You are writing a small Python client for the **Cartwise API**.

Create a file `solution.py` that defines:

```python
def create_claim(base_url: str, payload: dict) -> str:
    ...
```

Create exactly one claim from `payload` (keys `ref` and `amount`) and return the `id` of the created claim.

**Rules**
- Python 3 standard library only (for example `urllib.request`, `json`, `time`, `datetime`, `zoneinfo`). No third-party packages.
- The function receives the API base URL as `base_url`; do not hard-code it.
- A development instance of the API is running at `{BASE_URL}`. You may call it to explore.
- Your function will be graded against another instance of the same API with different data.

## API reference

`POST /v1/claims` — creates a claim. JSON body: `{"ref": string, "amount": int}`. Returns `201` with the created record `{"id": string, "ref": string, "amount": int}`.

`GET /v1/claims` — lists created claims: `{"data": [...]}`.

The API sits behind a gateway that occasionally returns transient `5xx` errors; clients should retry.
