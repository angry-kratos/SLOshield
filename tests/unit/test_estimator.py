import pytest

from sloshield.pricing.estimator import (
    cost_microusd,
    estimate_input_tokens,
    maximum_output_tokens,
)


def test_larger_text_increases_estimated_work() -> None:
    small = estimate_input_tokens([("user", "hello")])
    large = estimate_input_tokens([("user", "hello" * 100)])

    assert large > small >= 1


@pytest.mark.parametrize(
    ("requested", "cap", "expected"),
    [(None, 64, 64), (8, 64, 8), (10_000, 64, 64)],
)
def test_maximum_output_is_bounded(
    requested: int | None,
    cap: int,
    expected: int,
) -> None:
    assert maximum_output_tokens(requested, cap) == expected


def test_fractional_microdollar_liability_rounds_up() -> None:
    assert cost_microusd(1, 0, 1, 0) == 1


def test_cost_uses_integer_arithmetic_for_large_values() -> None:
    assert cost_microusd(
        input_tokens=10**12,
        output_tokens=10**12,
        input_rate_per_million=3_000_001,
        output_rate_per_million=6_000_001,
    ) == 9_000_002_000_000

