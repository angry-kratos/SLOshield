from collections.abc import Iterable


def estimate_input_tokens(messages: Iterable[tuple[str, str]]) -> int:
    """Return a deterministic conservative upper bound for textual work.

    The alpha counts UTF-8 bytes plus a small per-message framing allowance.
    It is intentionally described as an estimate, not provider tokenization.
    """

    total = 3
    for role, content in messages:
        total += len(role.encode("utf-8"))
        total += len(content.encode("utf-8"))
        total += 4
    return max(1, total)


def maximum_output_tokens(requested: int | None, configured_cap: int) -> int:
    if configured_cap <= 0:
        raise ValueError("configured output-token cap must be positive")
    if requested is None:
        return configured_cap
    if requested <= 0:
        raise ValueError("requested output tokens must be positive")
    return min(requested, configured_cap)


def cost_microusd(
    input_tokens: int,
    output_tokens: int,
    input_rate_per_million: int,
    output_rate_per_million: int,
) -> int:
    values = (
        input_tokens,
        output_tokens,
        input_rate_per_million,
        output_rate_per_million,
    )
    if any(value < 0 for value in values):
        raise ValueError("tokens and rates must be non-negative")
    numerator = (
        input_tokens * input_rate_per_million
        + output_tokens * output_rate_per_million
    )
    return (numerator + 999_999) // 1_000_000

