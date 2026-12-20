"""RF-216 inventory of ion-channel gating applicability on GtoPdb 2026.3.1.

Family membership and official VGIC/LGIC labels are recorded as observation
context only. Proven per-form mechanisms stay HOLD until TC-RF-208 delivers
them. The schema-inclusion decision remains exclude.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path

from bioetl.domain.normalization.target_ion_channel_gating import (
    GATING_DICTIONARY_VERSION,
    IUPHAR_CHANNEL_GUIDE_DOI,
    SCHEMA_INCLUSION_DECISION,
    infer_mechanism_from_official_subclass,
    normalize_gating_record,
    reread_gating_record,
)
from iuphar_target_class.csv_io import read_csv_records

ROOT = Path(__file__).resolve().parents[2]
FAMILY_CSV = (
    ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
)
TARGET_CSV = (
    ROOT / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_target.csv"
)
FAMILY_CSV_SHA256 = "3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3"  # pragma: allowlist secret
TARGET_CSV_SHA256 = "4756ff664c195aa5b54031d4403fe8eed8a144abfe9a6c3882978d1ec445b440"  # pragma: allowlist secret
RELEASE = "2026.3.1"
REQUIRED_FAMILIES: tuple[dict[str, str], ...] = (
    {
        "key": "K2P",
        "family_id": "0079",
        "family_name": "Two-pore domain potassium channels",
        "polymodal": "true",
    },
    {
        "key": "Kir",
        "family_id": "0074",
        "family_name": "Inwardly rectifying potassium channels",
        "polymodal": "true",
    },
    {
        "key": "CNG",
        "family_id": "0071",
        "family_name": "Cyclic nucleotide-regulated channels",
        "polymodal": "true",
    },
    {
        "key": "TRP",
        "family_id": "0078",
        "family_name": "Transient Receptor Potential channels",
        "polymodal": "true",
    },
    {
        "key": "BK",
        "family_id": "0069",
        "family_name": "Calcium- and sodium-activated potassium channels",
        "polymodal": "true",
    },
    {
        "key": "RyR",
        "family_id": "0125",
        "family_name": "Ryanodine receptors",
        "polymodal": "true",
    },
    {
        "key": "IP3R",
        "family_id": "0123",
        "family_name": "IP3 receptor",
        "polymodal": "true",
    },
)
NAX_CONTROL = {
    "key": "NaX",
    "gene_name": "SCN7A",
    "status": "absent_from_pinned_snapshot",
    "not_substituted_by": "NALCN",
    "nalcn_family_id": "0126",
    "nalcn_official_type": "Ion Channel.Other ion channel",
}
NEGATIVE_EXAMPLES: tuple[dict[str, str], ...] = (
    {
        "id": "vgic_label_without_function",
        "input": "Voltage-gated ion channels",
        "expected": "uncertain_empty_mechanism",
    },
    {
        "id": "lgic_label_without_function",
        "input": "Ligand-gated ion channels",
        "expected": "uncertain_empty_mechanism",
    },
    {
        "id": "auxiliary_transfer",
        "input": "pore_forming proven voltage transferred to KCNE-like auxiliary",
        "expected": "rejected",
    },
    {
        "id": "modulation_as_gating",
        "input": "modulation stored as gating_stimulus",
        "expected": "rejected",
    },
    {
        "id": "family_membership_as_mechanism",
        "input": "K2P/Kir/CNG/TRP/BK/RyR/IP3R family_id",
        "expected": "HOLD_no_mechanism_assignment",
    },
)
BLOCKED_DEPENDENCIES = (
    {
        "issue": 14655,
        "code": "TC-RF-208",
        "need": "proven per-form mechanisms, pore/auxiliary roles and 83-row registry",
    },
    {
        "issue": 14658,
        "code": "TC-RF-211",
        "need": "owner-accepted multidimensional axis model, including gating cardinality",
    },
    {
        "issue": 14659,
        "code": "TC-RF-212",
        "need": "versioned subclass vocabulary and aliases",
    },
    {
        "issue": 14660,
        "code": "TC-RF-213",
        "need": "stable taxonomy node identifiers",
    },
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pinned_csv(path: Path, digest: str) -> tuple[dict[str, str], ...]:
    raw = path.read_bytes()
    observed = hashlib.sha256(raw).hexdigest()
    if observed != digest:
        raise ValueError(f"Changed IUPHAR source: {path.name}")
    _, rows = read_csv_records(raw)
    return rows


def _family_index(rows: tuple[dict[str, str], ...]) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for row in rows:
        family_id = row["family_id"]
        if family_id in index and index[family_id] != row:
            raise ValueError(
                f"Duplicate family row with conflicting values: {family_id}"
            )
        index[family_id] = row
    return index


def _target_stats(
    rows: tuple[dict[str, str], ...], family_id: str
) -> dict[str, object]:
    matched = [row for row in rows if row["family_id"] == family_id]
    genes = sorted({row["gene_name"] for row in matched if row["gene_name"]})
    targets = sorted({row["target_id"] for row in matched if row["target_id"]})
    types = sorted({row["Type_name"] for row in matched if row["Type_name"]})
    return {
        "row_count": len(matched),
        "target_count": len(targets),
        "gene_count": len(genes),
        "official_types": types,
        "genes": genes,
    }


def build_inventory() -> dict[str, object]:
    """Return the deterministic RF-216 applicability inventory."""
    families = _family_index(_pinned_csv(FAMILY_CSV, FAMILY_CSV_SHA256))
    targets = _pinned_csv(TARGET_CSV, TARGET_CSV_SHA256)
    applicability: list[dict[str, object]] = []
    for spec in REQUIRED_FAMILIES:
        family = families.get(spec["family_id"])
        if family is None:
            raise ValueError(f"Missing required family {spec['key']}")
        if family["family_name"] != spec["family_name"]:
            raise ValueError(f"Family name drift for {spec['key']}")
        stats = _target_stats(targets, spec["family_id"])
        official_types = stats["official_types"]
        applicability.append(
            {
                "key": spec["key"],
                "family_id": spec["family_id"],
                "family_name": spec["family_name"],
                "official_family_type": family["type"],
                "official_target_types": official_types,
                "polymodal": spec["polymodal"] == "true",
                "mechanism_from_family_or_label": False,
                "assignment_status": "HOLD",
                "hold_reason": "proven_mechanisms_require_TC-RF-208",
                "snapshot": stats,
            }
        )
    scn7a = [
        row
        for row in targets
        if row.get("gene_name") == "SCN7A" or row.get("HGNC_NAME") == "SCN7A"
    ]
    nalcn = _target_stats(targets, "0126")
    nax = {
        **NAX_CONTROL,
        "scn7a_rows": len(scn7a),
        "nalcn_snapshot": nalcn,
        "mechanism_from_family_or_label": False,
        "assignment_status": "HOLD",
        "hold_reason": "NaX/SCN7A is absent from the pinned IUPHAR snapshot",
    }
    vgic = infer_mechanism_from_official_subclass("Voltage-gated ion channels")
    historical = normalize_gating_record(
        {
            "form_id": "CHEMBL2476",
            "official_subclass": "Voltage-gated ion channels",
            "effective_class": "Ion Channel",
            "effective_subclasses": ["Voltage-gated ion channels"],
        },
        axis_enabled=False,
    )
    return {
        "task": "TC-RF-216",
        "issue": 14663,
        "release": RELEASE,
        "dictionary_version": GATING_DICTIONARY_VERSION,
        "guide_doi": IUPHAR_CHANNEL_GUIDE_DOI,
        "family_csv_sha256": FAMILY_CSV_SHA256,
        "target_csv_sha256": TARGET_CSV_SHA256,
        "schema_inclusion": dict(SCHEMA_INCLUSION_DECISION),
        "axis_present": False,
        "handoff": {
            "required": False,
            "recipients": [14664, 14666, 14667],
            "reason": "axis excluded; profile qualification without the axis does not need this result",
        },
        "applicability": applicability,
        "nax": nax,
        "negative_examples": list(NEGATIVE_EXAMPLES),
        "vgic_negative_control": vgic,
        "historical_read_when_excluded": historical,
        "blocked_dependencies": list(BLOCKED_DEPENDENCIES),
        "completion": "BLOCKED",
    }


def check_inventory(payload: Mapping[str, object] | None = None) -> dict[str, object]:
    """Validate local contract invariants without claiming issue closure."""
    inventory = dict(payload or build_inventory())
    if inventory["family_csv_sha256"] != _sha256(FAMILY_CSV):
        raise ValueError("family CSV hash drift")
    if inventory["target_csv_sha256"] != _sha256(TARGET_CSV):
        raise ValueError("target CSV hash drift")
    if inventory["axis_present"] is not False:
        raise ValueError("axis must stay excluded from the current schema version")
    if inventory["schema_inclusion"] != SCHEMA_INCLUSION_DECISION:
        raise ValueError("schema inclusion decision drifted")
    vgic = inventory["vgic_negative_control"]
    if not isinstance(vgic, Mapping) or vgic.get("assertions") != []:
        raise ValueError("VGIC label filled a mechanism")
    applicability = inventory["applicability"]
    if not isinstance(applicability, list) or len(applicability) != 7:
        raise ValueError("applicability table must cover the seven snapshot families")
    for row in applicability:
        if not isinstance(row, Mapping):
            raise ValueError("applicability row must be an object")
        if row.get("mechanism_from_family_or_label") is not False:
            raise ValueError("family membership assigned a mechanism")
        if row.get("assignment_status") != "HOLD":
            raise ValueError("snapshot families must remain HOLD without RF-208")
    nax = inventory["nax"]
    if not isinstance(nax, Mapping) or nax.get("scn7a_rows") != 0:
        raise ValueError("NaX control must record SCN7A absence")
    joint = {
        "form_id": "polymodal-form",
        "official_subclass": "Voltage-gated ion channels",
        "assertions": [
            {
                "form_id": "polymodal-form",
                "component_role": "pore_forming",
                "status": "proven",
                "combination": "joint",
                "stimuli": ["voltage", "calcium"],
                "simultaneous": True,
                "context": {
                    "species": "Homo sapiens",
                    "isoform": "synthetic-control",
                    "complex_composition": "homomer",
                    "observation": "simultaneous A and B required",
                },
                "source_refs": ["synthetic:joint-control"],
            }
        ],
    }
    independent = {
        "form_id": "polymodal-form",
        "official_subclass": "Voltage-gated ion channels",
        "assertions": [
            {
                "form_id": "polymodal-form",
                "component_role": "pore_forming",
                "status": "proven",
                "combination": "independent",
                "stimuli": ["voltage"],
                "context": {
                    "species": "Homo sapiens",
                    "isoform": "synthetic-control",
                    "complex_composition": "homomer",
                    "observation": "voltage alone opens",
                },
                "source_refs": ["synthetic:independent-voltage"],
            },
            {
                "form_id": "polymodal-form",
                "component_role": "pore_forming",
                "status": "proven",
                "combination": "independent",
                "stimuli": ["calcium"],
                "context": {
                    "species": "Homo sapiens",
                    "isoform": "synthetic-control",
                    "complex_composition": "homomer",
                    "observation": "calcium alone opens",
                },
                "source_refs": ["synthetic:independent-calcium"],
            },
        ],
    }
    joint_forward = reread_gating_record(joint, axis_enabled=True)
    joint_reverse = reread_gating_record(joint, axis_enabled=True, reverse=True)
    independent_forward = reread_gating_record(independent, axis_enabled=True)
    independent_reverse = reread_gating_record(
        independent, axis_enabled=True, reverse=True
    )
    if joint_forward != joint_reverse or independent_forward != independent_reverse:
        raise ValueError("reread order changed the mechanism set")
    joint_assertions = joint_forward["assertions"]
    independent_assertions = independent_forward["assertions"]
    if not isinstance(joint_assertions, list) or not isinstance(
        independent_assertions, list
    ):
        raise ValueError("canonical assertions must be a list")
    if len(joint_assertions) != 1 or len(independent_assertions) != 2:
        raise ValueError("joint and independent stimuli were not kept distinct")
    inventory["local_controls"] = {
        "joint_assertion_count": 1,
        "independent_assertion_count": 2,
        "reread_order_stable": True,
    }
    return inventory


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Validate the RF-216 inventory"
    )
    args = parser.parse_args()
    payload = check_inventory() if args.check else build_inventory()
    sys.stdout.write(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    main()
