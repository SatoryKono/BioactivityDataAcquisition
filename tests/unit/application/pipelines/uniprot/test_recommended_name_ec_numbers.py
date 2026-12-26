"""Verify serialization of the recommended protein name's EC annotations."""

import pytest

from bioetl.application.pipelines.uniprot.extractors.extractor_helpers import (
    ExtractorHelper,
)
from bioetl.domain.types import JsonDict

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("recommended_name", "expected"),
    [
        (None, None),
        ({"ecNumbers": "1.1.1.1"}, None),
        ({"ecNumbers": [{"evidences": []}]}, None),
        (
            {"ecNumbers": [{"value": "1.1.1.1"}, {}, {"value": "2.7.1.1"}]},
            '["1.1.1.1","2.7.1.1"]',
        ),
    ],
)
def test_ec_numbers_keep_source_order_and_ignore_missing_values(
    recommended_name: JsonDict | None, expected: str | None
) -> None:
    assert ExtractorHelper.extract_ec_numbers(recommended_name) == expected
