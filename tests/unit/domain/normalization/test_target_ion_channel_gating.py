"""RF-216 domain contract for ion-channel gating mechanisms."""

from __future__ import annotations

import pytest

from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
)
from bioetl.domain.normalization.target_ion_channel_gating import (
    GatingContractError,
    coverage_unchanged_when_only_gating_changes,
    infer_mechanism_from_official_subclass,
    normalize_assertion,
    normalize_gating_record,
    reject_auxiliary_transfer,
    reread_gating_record,
    specific_subclass_coverage,
)
from bioetl.domain.normalization.target_subclass_decision import ion_channel_decision

pytestmark = [pytest.mark.unit, pytest.mark.no_api]

_CONTEXT = {
    "species": "Homo sapiens",
    "isoform": "synthetic-control",
    "complex_composition": "homomer",
    "observation": "controlled stimulus assay",
}


def _proven(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "form_id": "polymodal-form",
        "component_role": "pore_forming",
        "status": "proven",
        "combination": "single",
        "stimuli": ["voltage"],
        "context": dict(_CONTEXT),
        "source_refs": ["synthetic:voltage"],
    }
    payload.update(overrides)
    return payload


def test_official_vgic_label_does_not_fill_mechanism() -> None:
    inferred = infer_mechanism_from_official_subclass("Voltage-gated ion channels")
    assert inferred["status"] == "uncertain"
    assert inferred["assertions"] == []
    lgic = infer_mechanism_from_official_subclass("Ligand-gated ion channels")
    assert lgic["assertions"] == []


def test_ion_channel_decision_still_omits_gating() -> None:
    label, kind, reason, refs, subgroup, role = ion_channel_decision(
        {"target_id": "CHEMBL0"},
        {"reason": "not_found"},
    )
    assert label == "Unresolved ion channel subclass"
    assert kind == "unresolved"
    assert reason == "not_found"
    assert refs == ()
    assert subgroup is None
    assert role is None


def test_joint_and_independent_stimuli_reread_in_both_orders() -> None:
    joint = {
        "form_id": "polymodal-form",
        "official_subclass": "Voltage-gated ion channels",
        "assertions": [
            _proven(
                combination="joint",
                stimuli=["calcium", "voltage"],
                simultaneous=True,
                source_refs=["synthetic:joint"],
                context={**_CONTEXT, "observation": "A and B required together"},
            )
        ],
    }
    independent = {
        "form_id": "polymodal-form",
        "official_subclass": "Voltage-gated ion channels",
        "assertions": [
            _proven(
                combination="independent",
                stimuli=["voltage"],
                source_refs=["synthetic:voltage-alone"],
                context={**_CONTEXT, "observation": "voltage alone opens"},
            ),
            _proven(
                combination="independent",
                stimuli=["calcium"],
                source_refs=["synthetic:calcium-alone"],
                context={**_CONTEXT, "observation": "calcium alone opens"},
            ),
        ],
    }
    joint_a = reread_gating_record(joint, axis_enabled=True)
    joint_b = reread_gating_record(joint, axis_enabled=True, reverse=True)
    independent_a = reread_gating_record(independent, axis_enabled=True)
    independent_b = reread_gating_record(
        {
            **independent,
            "assertions": list(reversed(list(independent["assertions"]))),
        },
        axis_enabled=True,
        reverse=True,
    )
    assert joint_a == joint_b
    assert independent_a == independent_b
    assert len(joint_a["assertions"]) == 1
    assert joint_a["assertions"][0]["combination"] == "joint"
    assert joint_a["assertions"][0]["stimuli"] == ["calcium", "voltage"]
    assert len(independent_a["assertions"]) == 2
    assert {tuple(item["stimuli"]) for item in independent_a["assertions"]} == {
        ("voltage",),
        ("calcium",),
    }


def test_proven_mechanism_requires_source_and_pore_role() -> None:
    with pytest.raises(GatingContractError, match="source_refs"):
        normalize_assertion(_proven(source_refs=[]))
    with pytest.raises(GatingContractError, match="pore-forming"):
        normalize_assertion(_proven(component_role="auxiliary"))
    with pytest.raises(GatingContractError, match="official subclass"):
        normalize_assertion(_proven(source_refs=["Voltage-gated ion channels"]))


def test_auxiliary_subunit_does_not_inherit_pore_gating() -> None:
    source = {
        "form_id": "pore-form",
        "assertions": [_proven()],
    }
    with pytest.raises(GatingContractError, match="auxiliary subunit"):
        reject_auxiliary_transfer(source, "KCNE-like")


def test_non_gating_dimensions_are_rejected() -> None:
    with pytest.raises(GatingContractError, match="unknown gating stimuli"):
        normalize_assertion(_proven(stimuli=["modulation"]))
    with pytest.raises(GatingContractError, match="only gating_stimulus"):
        normalize_assertion(_proven(dimension="conductance"))


def test_unknown_mechanism_keeps_uncertainty() -> None:
    record = normalize_gating_record(
        {
            "form_id": "unknown-form",
            "official_subclass": "Other ion channels",
            "assertions": [
                {
                    "form_id": "unknown-form",
                    "component_role": "unknown",
                    "status": "uncertain",
                    "combination": "single",
                    "stimuli": [],
                    "context": _CONTEXT,
                    "source_refs": [],
                }
            ],
        },
        axis_enabled=True,
    )
    assert record["status"] == "uncertain"
    assert record["assertions"][0]["stimuli"] == []


def test_disabled_axis_preserves_historical_subclass_read() -> None:
    historical = normalize_gating_record(
        {
            "form_id": "CHEMBL2476",
            "official_subclass": "Voltage-gated ion channels",
            "effective_class": "Ion Channel",
            "effective_subclasses": ["Voltage-gated ion channels"],
            "assertions": [_proven(form_id="CHEMBL2476")],
        },
        axis_enabled=False,
    )
    assert historical["status"] == "historical"
    assert historical["assertions"] == []
    assert historical["effective_subclasses"] == ["Voltage-gated ion channels"]
    assert historical["official_subclass"] == "Voltage-gated ion channels"


def test_gating_only_change_does_not_increase_specific_subclass_coverage() -> None:
    before = [
        {
            "target_id": "CHEMBL2476",
            "effective_subclasses": ["Voltage-gated ion channels"],
        },
        {
            "target_id": "CHEMBL0",
            "effective_subclasses": ["Unresolved ion channel subclass"],
        },
    ]
    after = [
        {
            **before[0],
            "gating_mechanism": [_proven(form_id="CHEMBL2476")],
        },
        before[1],
    ]
    assert specific_subclass_coverage(before) == 1
    assert coverage_unchanged_when_only_gating_changes(before, after) is True


def test_contract_rejects_malformed_assertion_fields() -> None:
    with pytest.raises(GatingContractError, match="trimmed string"):
        normalize_assertion(_proven(form_id=" polymodal-form"))
    with pytest.raises(GatingContractError, match="sequence of strings"):
        normalize_assertion(_proven(stimuli="voltage"))
    with pytest.raises(GatingContractError, match="observation context"):
        normalize_assertion(_proven(context="Homo sapiens"))
    with pytest.raises(GatingContractError, match="unknown context fields"):
        normalize_assertion(_proven(context={**_CONTEXT, "assay": "extra"}))
    with pytest.raises(GatingContractError, match="exactly one stimulus"):
        normalize_assertion(_proven(stimuli=["voltage", "calcium"]))
    with pytest.raises(GatingContractError, match="at least two stimuli"):
        normalize_assertion(
            _proven(combination="joint", stimuli=["voltage"], simultaneous=True)
        )
    with pytest.raises(GatingContractError, match="separate single-stimulus"):
        normalize_assertion(
            _proven(combination="independent", stimuli=["voltage", "calcium"])
        )
    with pytest.raises(GatingContractError, match="unsupported assertion status"):
        normalize_assertion(_proven(status="inferred"))
    with pytest.raises(GatingContractError, match="unsupported component role"):
        normalize_assertion(_proven(component_role="scaffold"))
    with pytest.raises(GatingContractError, match="unsupported combination"):
        normalize_assertion(_proven(combination="either"))
    with pytest.raises(GatingContractError, match="simultaneous stimulus"):
        normalize_assertion(
            _proven(
                combination="joint",
                stimuli=["voltage", "calcium"],
                simultaneous=False,
            )
        )
    with pytest.raises(GatingContractError, match="reserved for joint"):
        normalize_assertion(_proven(simultaneous=True))


def test_contract_rejects_malformed_records_and_keeps_label_coverage() -> None:
    with pytest.raises(GatingContractError, match="official_subclass"):
        normalize_gating_record(
            {"form_id": "x", "official_subclass": 1},
            axis_enabled=True,
        )
    with pytest.raises(GatingContractError, match="assertions must be a sequence"):
        normalize_gating_record(
            {"form_id": "x", "assertions": "voltage"},
            axis_enabled=True,
        )
    with pytest.raises(GatingContractError, match="each assertion must be an object"):
        normalize_gating_record(
            {"form_id": "x", "assertions": ["voltage"]},
            axis_enabled=True,
        )
    assert (
        specific_subclass_coverage(
            [
                {
                    "target_id": "",
                    "effective_subclasses": ["Voltage-gated ion channels"],
                },
                {
                    "target_id": "CHEMBL1",
                    "effective_subclasses": "Voltage-gated ion channels",
                },
                {"target_id": "CHEMBL2", "effective_subclasses": None},
                {
                    "target_id": "CHEMBL3",
                    "target_working_subclass": "Other ion channels",
                },
            ]
        )
        == 2
    )


def test_reviewed_vgic_projection_does_not_emit_gating_field() -> None:
    row = {
        "target_id": "CHEMBL2830",
        "effective_class": "Ion Channel",
        "component_accessions": '["P15381"]',
        "primary_component_id": 1159,
        "target_subclass_status": "unassigned",
        "target_subclass_evidence": (
            '{"source":null,"release":null,"provider_target_id":null,'
            '"target_id":"CHEMBL2830","taxon":"9986","entity":"SINGLE PROTEIN",'
            '"scope":"target","component_id":"1159","accession":"P15381",'
            '"snapshot_id":null,"profile_sha256":null,'
            '"rule_version":"target-subclass-1.0.0","reason":"source_unavailable"}'
        ),
    }
    projected = project_effective_subclass(row)
    assert "gating_mechanism" not in projected
    assert projected["effective_subclasses"] == '["Voltage-gated ion channels"]'
