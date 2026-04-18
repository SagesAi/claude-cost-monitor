"""Pricing models and cost calculation for Claude Code token usage."""

# Pricing per million tokens (Sonnet 4 defaults)
PRICING = {
    "claude-sonnet": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    "claude-opus":   {"input": 15.0, "output": 75.0, "cache_read": 1.5, "cache_write": 18.75},
    "claude-haiku":  {"input": 0.8, "output": 4.0,  "cache_read": 0.08, "cache_write": 1.0},
    "default":       {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
}


def get_pricing(model: str) -> dict:
    for key in PRICING:
        if key in (model or "").lower():
            return PRICING[key]
    return PRICING["default"]


def calc_cost(usage: dict, model: str) -> float:
    p = get_pricing(model)
    inp   = usage.get("input_tokens", 0)
    out   = usage.get("output_tokens", 0)
    cr    = usage.get("cache_read_input_tokens", 0)
    cw    = usage.get("cache_creation_input_tokens", 0)
    return (inp * p["input"] + out * p["output"] +
            cr * p["cache_read"] + cw * p["cache_write"]) / 1_000_000
