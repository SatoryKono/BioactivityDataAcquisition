"""Versioned candidate cascade vocabulary and scope-bound evidence contract."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from types import MappingProxyType

from bioetl.domain.normalization.target_family_subclass_catalog import (
    LOCAL_OTHER_PROTEIN_LABELS,
)

CASCADE_CATALOG_SHA256 = "e59c34801986cfad0a7fd7d09da7a23293e2a8deae5b55b63c55aec3b600aff9"  # pragma: allowlist secret
PROTEIN_CLASS_SHA256 = "c279643582b20fc71fce1acc4ac098695b797bb5c3fc332c867317f50e7906de"  # pragma: allowlist secret
CASCADE_SOURCE = "BioETL candidate cascade"
CASCADE_RULE = "rf006-cascade-1.0.0"
CASCADE_EVIDENCE_FIELD = "candidate_cascade"
STEP8_SOURCE = "BioETL ADR-068 step 8"
STEP8_RULE = "rf005-step8-1.0.0"
STEP8_UNCHARACTERIZED = "Uncharacterized proteins"
_ENZYME_CLASS = "Enzyme"
_OTHER_PROTEIN_TARGET_CLASS = "Other Protein Target"
# Direct evidence steps. Step 7 is the frozen parent mode and is never a vote.
# Step 8 is the ADR-068 1.3.0 Variant B accounting terminal.
STANDALONE_CASCADE_STEPS = frozenset({1, 2, 3, 5})
COMPOSITE_CASCADE_STEPS = frozenset({1, 2, 3, 4, 5, 6})
CASCADE_TERMINAL_STEP = 7
CASCADE_ACCOUNTING_STEP = 8
BROAD_WORKING_LABELS = MappingProxyType(
    {
        _ENZYME_CLASS: "Enzymes",
        _OTHER_PROTEIN_TARGET_CLASS: "Other protein targets",
    }
)
CASCADE_MODES = MappingProxyType(
    {
        _ENZYME_CLASS: "Hydrolase",
        "Ion Channel": "Voltage-gated ion channels",
        _OTHER_PROTEIN_TARGET_CLASS: "RNA-binding proteins (RBPs)",
        "Receptor": "G protein-coupled receptors",
        "Transporter": "SLC",
    }
)
CASCADE_PARENTS = MappingProxyType(
    {
        **dict.fromkeys(
            (
                "Enzyme cofactor",
                "Enzyme inhibitor",
                "Enzyme-associated protein",
                "Hydrolase",
                "Isomerase",
                "Kinase",
                "Ligase",
                "Lyase",
                "Multifunctional",
                "Oxidoreductase",
                "Regulatory enzyme subunit",
                "Transferase",
                "Translocase",
            ),
            _ENZYME_CLASS,
        ),
        **dict.fromkeys(
            (
                "Ligand-gated ion channels",
                "Other ion channels",
                "Voltage-gated ion channels",
            ),
            "Ion Channel",
        ),
        **dict.fromkeys(
            sorted(LOCAL_OTHER_PROTEIN_LABELS), _OTHER_PROTEIN_TARGET_CLASS
        ),
        **dict.fromkeys(
            (
                "Catalytic receptors",
                "G protein-coupled receptors",
            ),
            "Receptor",
        ),
        **dict.fromkeys(
            (
                "ABC",
                "F-type ATPases",
                "P-type ATPases",
                "SLC",
                "V-type ATPases",
            ),
            "Transporter",
        ),
    }
)


def evidence_hash(
    scope: Mapping[str, object], *, parent: str, label: str, step: int, basis: str
) -> str:
    """Bind one candidate rule to canonical component identity and source pin."""
    value = [
        CASCADE_CATALOG_SHA256,
        PROTEIN_CLASS_SHA256 if step == 0 else None,
        *(
            str(scope[key])
            for key in ("target_id", "component_id", "taxon", "accession")
        ),
        parent,
        label,
        step,
        basis,
    ]
    canonical = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
