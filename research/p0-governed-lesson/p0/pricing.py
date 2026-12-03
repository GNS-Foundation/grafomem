"""Prices and spend accounting (SPEC §3, §5 cost checkpoint, K5).

Source: platform.claude.com/docs/en/about-claude/pricing, read 2026-12-03.
P0 sends no cache_control, so only base input and output apply; cache fields are
still charged if the API ever reports them, at the listed cache prices.

USD is counted 1:1 as EUR against the €500 cap. That overstates spend while 1 USD < 1 EUR,
which is the safe direction for a cap.
"""

from __future__ import annotations

PRICES_USD_PER_MTOK = {
    # model: (input, output, cache_write_5m, cache_read)
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    # Haiku 5.5 is tiered by prompt length; P0's 60k-token per-run cap keeps every request
    # under 100k, so the lower tier applies. A request above it raises rather than misprice.
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
HAIKU_TIER_LIMIT = 100_000

CAP_EUR = 500.0
CHECKPOINT_EUR = 300.0
USD_TO_EUR = 1.0  # conservative (see module docstring)


def request_cost_usd(model: str, usage: dict) -> float:
    if model not in PRICES_USD_PER_MTOK:
        raise KeyError(f"no price for {model!r}; add it with its source before running")
    i, o, cw, cr = PRICES_USD_PER_MTOK[model]
    inp = usage.get("input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    cwt = usage.get("cache_creation_input_tokens", 0) or 0
    crt = usage.get("cache_read_input_tokens", 0) or 0
    if model == "claude-haiku-5-5" and inp + cwt + crt > HAIKU_TIER_LIMIT:
        raise ValueError("prompt above Haiku's 100k tier; the per-run cap should have prevented this")
    return (inp * i + out * o + cwt * cw + crt * cr) / 1_000_000


def billed_tokens(usage: dict) -> int:
    return sum(int(usage.get(k, 0) or 0) for k in
               ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


def worst_case_run_usd(model: str, token_cap: int) -> float:
    """Upper bound for a run whose close record is missing: every capped token at the output price."""
    return token_cap * PRICES_USD_PER_MTOK[model][1] / 1_000_000
