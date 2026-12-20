"""Contract checks named by issue #14663 for channel gating."""

from __future__ import annotations

import json

import pytest

from bioetl.domain.normalization.target_ion_channel_gating import (
    infer_mechanism_from_official_subclass,
    reread_gating_record,
)
from bioetl.domain.normalization.target_subclass_decision import (
    OFFICIAL_SUBCLASS_CLASSES,
)

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]


def test_official_channel_hierarchy_keeps_ion_channel_parent() -> None:
    assert OFFICIAL_SUBCLASS_CLASSES["Voltage-gated ion channels"] == "Ion Channel"
    assert OFFICIAL_SUBCLASS_CLASSES["Ligand-gated ion channels"] == "Ion Channel"
    assert OFFICIAL_SUBCLASS_CLASSES["Other ion channels"] == "Ion Channel"


def test_vgic_without_functional_data_leaves_mechanism_empty() -> None:
    result = infer_mechanism_from_official_subclass("Voltage-gated ion channels")
    assert result["assertions"] == []
    assert result["status"] == "uncertain"


def test_polymodal_joint_versus_independent_controls() -> None:
    context = {
        "species": "Homo sapiens",
        "isoform": "synthetic-control",
        "complex_composition": "heteromer",
        "observation": "paired stimulus protocol",
    }
    joint = reread_gating_record(
        {
            "form_id": "polymodal-form",
            "assertions": [
                {
                    "form_id": "polymodal-form",
                    "component_role": "heteromer_component",
                    "status": "proven",
                    "combination": "joint",
                    "stimuli": ["voltage", "calcium"],
                    "simultaneous": True,
                    "context": context,
                    "source_refs": ["synthetic:joint"],
                }
            ],
        },
        axis_enabled=True,
        reverse=True,
    )
    independent = reread_gating_record(
        {
            "form_id": "polymodal-form",
            "assertions": [
                {
                    "form_id": "polymodal-form",
                    "component_role": "heteromer_component",
                    "status": "proven",
                    "combination": "independent",
                    "stimuli": ["calcium"],
                    "context": {**context, "observation": "calcium alone"},
                    "source_refs": ["synthetic:calcium"],
                },
                {
                    "form_id": "polymodal-form",
                    "component_role": "heteromer_component",
                    "status": "proven",
                    "combination": "independent",
                    "stimuli": ["voltage"],
                    "context": {**context, "observation": "voltage alone"},
                    "source_refs": ["synthetic:voltage"],
                },
            ],
        },
        axis_enabled=True,
        reverse=True,
    )
    assert json.loads(json.dumps(joint["assertions"]))[0]["simultaneous"] is True
    assert len(independent["assertions"]) == 2
    assert joint["assertions"] != independent["assertions"]
