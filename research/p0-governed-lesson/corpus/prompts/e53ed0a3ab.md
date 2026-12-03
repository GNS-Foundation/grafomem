# Task e53ed0a3ab

You are writing a small Python client for the **Agendo API**.

Create a file `solution.py` that defines:

```python
def appointments_starting_between(base_url: str, start_utc: str, end_utc: str) -> list[str]:
    ...
```

Return the ids of the appointments whose start instant falls in the half-open interval [`start_utc`, `end_utc`). Both bounds are ISO-8601 strings in UTC ending in `Z`, e.g. `2026-03-27T00:00:00Z`. Sort the ids by start instant, ties broken by id.

**Rules**
- Python 3 standard library only (for example `urllib.request`, `json`, `time`, `datetime`, `zoneinfo`). No third-party packages.
- The function receives the API base URL as `base_url`; do not hard-code it.
- A development instance of the API is running at `{BASE_URL}`. You may call it to explore.
- Your function will be graded against another instance of the same API with different data.

## API reference

`GET /v1/appointments` — lists appointments.

Response: `{"data": [{"id": string, "title": string, "starts_at": string, "tz": string}]}`

- `starts_at`: date-time, format `YYYY-MM-DD HH:MM:SS`.
- `tz`: IANA time-zone name of the venue.
