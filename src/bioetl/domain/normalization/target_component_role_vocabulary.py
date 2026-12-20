"""Controlled biological-role vocabulary for TC-RF-215."""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

ROLE_VOCABULARY_VERSION: Final = "rf215-component-roles-1.0.0"
UNKNOWN_ROLE_ID: Final = "unknown"
SUBJECT_COMPONENT: Final = "component"
SUBJECT_COMPLEX: Final = "complex"

ROLE_IDS: Final = (
    "catalytic_subunit",
    "regulatory_subunit",
    "pore_forming_subunit",
    "auxiliary_subunit",
    "ligand_binding_subunit",
    "adapter",
    "scaffold",
    UNKNOWN_ROLE_ID,
)
ROLE_BOUNDARIES: Final = MappingProxyType(
    {
        "catalytic_subunit": (
            "The subunit carries the catalytic site. Ligand binding without "
            "catalysis is ligand_binding_subunit; modulation without catalysis "
            "is regulatory_subunit."
        ),
        "regulatory_subunit": (
            "The subunit modulates activity and is not the catalytic site. "
            "A catalytic complex function is not copied onto this subunit."
        ),
        "pore_forming_subunit": (
            "The subunit forms the ion-conducting or translocation pore. "
            "A partner that only modulates gating is auxiliary_subunit."
        ),
        "auxiliary_subunit": (
            "The subunit modulates a channel or complex and does not form the "
            "pore or the catalytic site."
        ),
        "ligand_binding_subunit": (
            "The subunit binds a ligand. Binding alone is neither catalysis "
            "nor pore formation."
        ),
        "adapter": (
            "The protein links partners. It is not the structural framework "
            "of the whole complex."
        ),
        "scaffold": (
            "The protein is the structural framework of the complex. A linker "
            "that only joins partners is adapter."
        ),
        UNKNOWN_ROLE_ID: (
            "The role is not established. Unknown is distinct from proven "
            "absence and cannot promote a new subclass."
        ),
    }
)
COMPLEX_TARGET_TYPES: Final = frozenset({"PROTEIN COMPLEX", "PROTEIN COMPLEX GROUP"})
FORM_TRANSFER_BLOCKS: Final = frozenset(
    {"fragment", "isoform", "processed chain", "chain missing"}
)


def normalize_role_id(value: object) -> str | None:
    """Return a vocabulary identifier or None when the token is unsupported."""
    if not isinstance(value, str):
        return None
    token = value.strip()
    if token in ROLE_IDS:
        return token
    return None
