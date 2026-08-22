import pytest

from sloshield.config import ModelPricing
from sloshield.errors import UnknownPricing
from sloshield.models import Usage
from sloshield.pricing.catalogue import PricingCatalogue


def test_catalogue_uses_integer_ceil_for_estimate_and_actual_usage() -> None:
    catalogue = PricingCatalogue(
        {
            "priced-model": ModelPricing(
                input_microusd_per_million_tokens=1_500_000,
                output_microusd_per_million_tokens=2_250_000,
            )
        }
    )

    assert catalogue.estimate("priced-model", 2, 3) == 10
    assert catalogue.actual("priced-model", Usage(4, 2)) == 11


def test_unknown_model_pricing_is_typed_rejection() -> None:
    catalogue = PricingCatalogue({"known": ModelPricing()})

    with pytest.raises(UnknownPricing):
        catalogue.estimate("unknown", 1, 1)
    with pytest.raises(UnknownPricing):
        catalogue.actual("unknown", Usage(1, 1))
