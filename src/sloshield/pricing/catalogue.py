from __future__ import annotations

from collections.abc import Mapping

from sloshield.config import ModelPricing
from sloshield.errors import UnknownPricing
from sloshield.models import Usage
from sloshield.pricing.estimator import cost_microusd


class PricingCatalogue:
    """Configured model prices used for reservation and settlement."""

    def __init__(self, prices: Mapping[str, ModelPricing]) -> None:
        if not prices:
            raise ValueError("pricing catalogue must not be empty")
        self._prices = dict(prices)

    def estimate(
        self,
        model_name: str,
        input_tokens: int,
        maximum_output_tokens: int,
    ) -> int:
        price = self._price(model_name)
        return cost_microusd(
            input_tokens,
            maximum_output_tokens,
            price.input_microusd_per_million_tokens,
            price.output_microusd_per_million_tokens,
        )

    def actual(self, model_name: str, usage: Usage) -> int:
        price = self._price(model_name)
        return cost_microusd(
            usage.input_tokens,
            usage.output_tokens,
            price.input_microusd_per_million_tokens,
            price.output_microusd_per_million_tokens,
        )

    def _price(self, model_name: str) -> ModelPricing:
        try:
            return self._prices[model_name]
        except KeyError as error:
            raise UnknownPricing() from error
