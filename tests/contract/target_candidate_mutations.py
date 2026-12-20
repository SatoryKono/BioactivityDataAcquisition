"""In-memory AUD-002 corruptions shared by standalone and joined candidate tests."""

from __future__ import annotations

import json
from collections.abc import Mapping

from bioetl.domain.normalization.json import serialize_json_canonical
from bioetl.domain.normalization.target_effective_subclass import (
    project_effective_subclass,
)

_GPCR = "CHEMBL1785"
_HYDROLASE = "CHEMBL1786"
_ATPASE = "CHEMBL1807"
MUTATIONS = (
    (_GPCR, "wrong_accession"),
    (_GPCR, "unknown_subgroup"),
    (_GPCR, "wrong_receptor_family"),
    (_GPCR, "hydrolase_on_gpcr"),
    (_GPCR, "wrong_provider_target"),
    (_GPCR, "changed_paths"),
    (_GPCR, "changed_snapshot"),
    (_GPCR, "changed_profile"),
    (_GPCR, "changed_release"),
    (_HYDROLASE, "transporter_on_enzyme"),
    (_HYDROLASE, "unknown_label"),
    (_HYDROLASE, "wrong_component"),
    (_HYDROLASE, "wrong_target"),
    (_HYDROLASE, "wrong_taxon"),
    (_HYDROLASE, "wrong_entity"),
    (_HYDROLASE, "missing_parent"),
    (_HYDROLASE, "empty_ec_sources"),
    (_HYDROLASE, "unknown_source"),
    (_HYDROLASE, "unknown_reason"),
    (_HYDROLASE, "unknown_rule"),
    (_ATPASE, "reprojected_slc"),
    (_ATPASE, "false_fallback"),
    ("CHEMBL3610", "override_no_go"),
    ("CHEMBL5216", "missing_form_review"),
)

_FIELDS = {
    "unknown_subgroup": {"target_subgroup": "invented"},
    "hydrolase_on_gpcr": {"effective_subclasses": '["Hydrolase"]'},
    "wrong_receptor_family": {
        "iuphar_subclasses": '["Catalytic receptors"]',
        "target_working_subclass": "Catalytic receptors",
        "effective_subclasses": '["Catalytic receptors"]',
        "target_subgroup": None,
    },
    "changed_paths": {
        "iuphar_family_paths": '[{"family_id":"11","root_to_leaf":["688","694","11"]}]',
        "iuphar_family_ids": '["11"]',
    },
    "changed_profile": {"target_class_profile_sha256": "f" * 64},
    "transporter_on_enzyme": {"target_working_subclass": "SLC"},
    "unknown_label": {"target_working_subclass": "invented"},
    "missing_parent": {"effective_class": None},
    "reprojected_slc": {"target_working_subclass": "SLC"},
    "false_fallback": {
        "target_working_subclass": "Other Transporter",
        "target_subclass_status": "fallback",
    },
    "override_no_go": {
        "target_working_subclass": "Cyclins",
        "target_subclass_status": "local",
    },
}
_EVIDENCE = {
    "wrong_accession": {"accession": "P11172"},
    "wrong_provider_target": {"provider_target_id": "833"},
    "changed_snapshot": {"snapshot_id": "unapproved-snapshot"},
    "changed_profile": {"profile_sha256": "f" * 64},
    "changed_release": {"release": "unapproved-release"},
    "wrong_component": {"component_id": "101"},
    "wrong_target": {"target_id": _ATPASE},
    "wrong_taxon": {"taxon": "10116"},
    "wrong_entity": {"entity": "PROTEIN COMPLEX"},
    "empty_ec_sources": {"ec_sources": []},
    "unknown_source": {"source": "unreviewed"},
    "unknown_reason": {"reason": "unreviewed"},
    "unknown_rule": {"rule_version": "unreviewed"},
    "false_fallback": {"reason": "other_transporter_branch"},
}


def mutate(row: Mapping[str, object], mutation: str) -> dict[str, object]:
    """Return a distinct corrupted record without modifying the control."""
    changed = {**row, **_FIELDS.get(mutation, {})}
    evidence = json.loads(str(row["target_subclass_evidence"]))
    evidence.update(_EVIDENCE.get(mutation, {}))
    if mutation == "missing_form_review":
        del evidence["form_review"]
    changed["target_subclass_evidence"] = serialize_json_canonical(evidence)
    if mutation in {"reprojected_slc", "false_fallback"}:
        changed.update(project_effective_subclass(changed))
    assert changed != row, mutation
    return changed
