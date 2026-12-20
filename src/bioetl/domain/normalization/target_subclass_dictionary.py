"""Versioned subclass labels and aliases keyed by source, layer and dimension."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

from bioetl.domain.normalization.target_effective_enzyme_subclass import (
    EC_ENZYME_SUBCLASS_LABELS,
    MULTIFUNCTIONAL_ENZYME_SUBCLASS,
)
from bioetl.domain.normalization.target_family_subclass_catalog import (
    LOCAL_OTHER_PROTEIN_LABELS,
)
from bioetl.domain.normalization.target_subclass_decision import (
    OFFICIAL_SUBCLASS_CLASSES,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    NUCLEAR_RECEPTOR_SUBCLASS,
)

DICTIONARY_VERSION = "1.0.0"
GENERIC_SUBCLASS_LABEL = "Other protein targets"
OTHER_PROTEIN_TARGET_CLASS = "Other Protein Target"
GPCR_EFFECTIVE_LABEL = "G protein-coupled receptors"
UPDATE_ORDER = (
    "validate_key",
    "require_dimension",
    "exact_lookup",
    "scoped_alias",
    "collision_exit",
    "hold",
)
KEY_FIELDS = (
    "source",
    "layer",
    "target_class",
    "version",
    "dimension_id",
    "original_label",
)

_ENZYME_ROLE_LABELS = frozenset(
    {
        "Enzyme cofactor",
        "Enzyme inhibitor",
        "Enzyme-associated protein",
        "Regulatory enzyme subunit",
    }
)
_TRANSPORTER_LABELS = frozenset(
    {"ABC", "SLC", "P-type ATPases", "F-type ATPases", "V-type ATPases"}
)
_TRANSPORTER_ROLE_LABELS = frozenset(
    {"KATP regulatory subunit", "Non-catalytic beta subunit"}
)
_ION_LABELS = frozenset(
    {
        "Ligand-gated ion channels",
        "Voltage-gated ion channels",
        "Other ion channels",
    }
)
_UNRESOLVED_LABELS = frozenset(
    {"Unresolved enzyme subclass", "Unresolved transporter subclass"}
)
_PROVIDER_TYPE_NAMES = (
    "Enzyme",
    "Enzyme.Hydrolase",
    "Enzyme.Isomerase",
    "Enzyme.Ligase",
    "Enzyme.Lyase",
    "Enzyme.Multifunctional",
    "Enzyme.Oxidoreductase",
    "Enzyme.Transferase",
    "Ion Channel",
    "Ion Channel.Ligand-gated ion channel",
    "Ion Channel.Other ion channel",
    "Ion Channel.Voltage-gated ion channel",
    OTHER_PROTEIN_TARGET_CLASS,
    "Receptor",
    "Receptor.Catalytic Receptor",
    "Receptor.G protein-coupled receptor",
    "Receptor.Nuclear Hormone Receptor",
    "Transporter.ATP-binding cassette transporter",
    "Transporter.ATPase",
    "Transporter.SLC superfamily of solute carrier",
)


class LabelKey(NamedTuple):
    """Full lookup key. Alias and collision checks use the same six fields."""

    source: str
    layer: str
    target_class: str
    version: str
    dimension_id: str
    original_label: str


class DictionaryNode(NamedTuple):
    """One versioned label. The original text is never discarded."""

    key: LabelKey
    canonical_label: str
    status: str
    parent: str
    relation: str
    counts_as_specific: bool
    note: str


class LabelResolution(NamedTuple):
    """Outcome of one lookup. ``original_label`` is always the input text."""

    source: str
    layer: str
    target_class: str
    version: str
    dimension_id: str
    original_label: str
    canonical_label: str | None
    status: str
    relation: str
    reason: str


class Assignment(NamedTuple):
    """One target label observation used for counting and reconciliation."""

    target_id: str
    source: str
    layer: str
    target_class: str
    version: str
    dimension_id: str | None
    original_label: str
    target_subgroup: str | None = None


class AssignmentCounts(NamedTuple):
    """Dictionary size, unique pairs and unique specific target ids."""

    dictionary_size: int
    assignment_count: int
    specific_target_count: int


class ExceptionRecord(NamedTuple):
    """Explained gap or retained historical text."""

    code: str
    status: str
    detail: str


def _node(
    source: str,
    layer: str,
    target_class: str,
    dimension_id: str,
    original_label: str,
    canonical_label: str,
    status: str,
    relation: str,
    counts_as_specific: bool,
    note: str,
) -> DictionaryNode:
    return DictionaryNode(
        LabelKey(
            source,
            layer,
            target_class,
            DICTIONARY_VERSION,
            dimension_id,
            original_label,
        ),
        canonical_label,
        status,
        target_class,
        relation,
        counts_as_specific,
        note,
    )


def _identity_nodes() -> tuple[DictionaryNode, ...]:
    nodes: list[DictionaryNode] = []
    for label, parent in sorted(OFFICIAL_SUBCLASS_CLASSES.items()):
        specific = label != GENERIC_SUBCLASS_LABEL and label not in {
            "Enzymes",
            "Transporters",
        }
        nodes.append(
            _node(
                "iuphar",
                "working",
                parent,
                "pharmacology",
                label,
                label,
                "current",
                "identity",
                specific,
                "Working subclass text stays distinct from the effective label.",
            )
        )
        nodes.append(
            _node(
                "iuphar",
                "official",
                parent,
                "pharmacology",
                label,
                label,
                "current",
                "identity",
                specific,
                "Official IUPHAR text is retained and is not auto-replaced.",
            )
        )
    for label in sorted(EC_ENZYME_SUBCLASS_LABELS):
        nodes.append(
            _node(
                "bioetl",
                "effective",
                "Enzyme",
                "catalysis",
                label,
                label,
                "current",
                "identity",
                True,
                "EC-derived enzyme subclass.",
            )
        )
    nodes.append(
        _node(
            "bioetl",
            "effective",
            "Enzyme",
            "catalysis",
            MULTIFUNCTIONAL_ENZYME_SUBCLASS,
            MULTIFUNCTIONAL_ENZYME_SUBCLASS,
            "current",
            "identity",
            True,
            "Historical Multifunctional label is retained.",
        )
    )
    for label in sorted(_ENZYME_ROLE_LABELS):
        nodes.append(
            _node(
                "bioetl",
                "effective",
                "Enzyme",
                "role",
                label,
                label,
                "current",
                "identity",
                True,
                "Component role stays on the role axis and does not replace family.",
            )
        )
    for label in sorted(_ION_LABELS):
        nodes.append(
            _node(
                "bioetl",
                "effective",
                "Ion Channel",
                "gating",
                label,
                label,
                "current",
                "identity",
                True,
                "Ion-channel subclass on the gating axis.",
            )
        )
    for label in sorted(_TRANSPORTER_LABELS):
        nodes.append(
            _node(
                "bioetl",
                "effective",
                "Transporter",
                "family",
                label,
                label,
                "current",
                "identity",
                True,
                "Transporter family subclass.",
            )
        )
    for label in sorted(_TRANSPORTER_ROLE_LABELS):
        nodes.append(
            _node(
                "bioetl",
                "effective",
                "Transporter",
                "role",
                label,
                label,
                "current",
                "identity",
                True,
                "Transporter component role stays on the role axis.",
            )
        )
    nodes.append(
        _node(
            "bioetl",
            "effective",
            "Transporter",
            "family",
            "Other Transporter",
            "Other Transporter",
            "generic",
            "identity",
            False,
            "Shared transporter label is excluded from the specific count.",
        )
    )
    nodes.append(
        _node(
            "bioetl",
            "effective",
            "Receptor",
            "family",
            NUCLEAR_RECEPTOR_SUBCLASS,
            NUCLEAR_RECEPTOR_SUBCLASS,
            "current",
            "identity",
            True,
            "Effective Nuclear receptor is not an alias of the working label.",
        )
    )
    nodes.append(
        _node(
            "bioetl",
            "effective",
            "Receptor",
            "pharmacology",
            GPCR_EFFECTIVE_LABEL,
            GPCR_EFFECTIVE_LABEL,
            "current",
            "identity",
            True,
            "Effective GPCR label.",
        )
    )
    nodes.append(
        _node(
            "bioetl",
            "effective",
            "Receptor",
            "pharmacology",
            "Catalytic receptors",
            "Catalytic receptors",
            "current",
            "identity",
            True,
            "Effective catalytic-receptor label.",
        )
    )
    for label in sorted(LOCAL_OTHER_PROTEIN_LABELS):
        nodes.append(
            _node(
                "rf001b",
                "local",
                OTHER_PROTEIN_TARGET_CLASS,
                "family",
                label,
                label,
                "current",
                "identity",
                True,
                "Approved local Other Protein Target family label.",
            )
        )
    for label in sorted(_UNRESOLVED_LABELS):
        parent = "Enzyme" if "enzyme" in label else "Transporter"
        nodes.append(
            _node(
                "bioetl",
                "effective",
                parent,
                "family",
                label,
                label,
                "unresolved",
                "identity",
                False,
                "Unresolved labels are excluded from the specific-subclass count.",
            )
        )
    nodes.append(
        _node(
            "bioetl",
            "effective",
            OTHER_PROTEIN_TARGET_CLASS,
            "pharmacology",
            GENERIC_SUBCLASS_LABEL,
            GENERIC_SUBCLASS_LABEL,
            "generic",
            "identity",
            False,
            "Generic shared label is excluded from the specific-subclass count.",
        )
    )
    nodes.append(
        _node(
            "rf001b",
            "local",
            OTHER_PROTEIN_TARGET_CLASS,
            "family",
            "Other immune checkpoint proteins",
            "Other immune checkpoint proteins",
            "hold",
            "identity",
            False,
            "HOLD_CATEGORY: category 949 stays outside the approved vocabulary.",
        )
    )
    return tuple(nodes)


def _alias_nodes() -> tuple[DictionaryNode, ...]:
    return (
        _node(
            "rf001b",
            "local",
            OTHER_PROTEIN_TARGET_CLASS,
            "family",
            "Cyclins (CCN)",
            "Cyclins",
            "alias",
            "alias",
            True,
            "Exact local alias. The source string Cyclins (CCN) is retained.",
        ),
        _node(
            "owner-979",
            "owner",
            "Receptor",
            "pharmacology",
            "GPCR",
            GPCR_EFFECTIVE_LABEL,
            "alias",
            "alias",
            True,
            "Owner packet GPCR_42 only. Official and other layers keep GPCR.",
        ),
    )


def _provider_nodes() -> tuple[DictionaryNode, ...]:
    nodes = []
    for label in _PROVIDER_TYPE_NAMES:
        parent = label.split(".", 1)[0]
        nodes.append(
            _node(
                "gtopdb",
                "provider",
                parent,
                "provider",
                label,
                label,
                "historical",
                "identity",
                False,
                "Provider Type_name is historical text and is not rewritten.",
            )
        )
    return tuple(nodes)


def _index(nodes: Sequence[DictionaryNode]) -> dict[LabelKey, DictionaryNode]:
    indexed: dict[LabelKey, DictionaryNode] = {}
    for node in nodes:
        previous = indexed.get(node.key)
        if previous is not None and previous.canonical_label != node.canonical_label:
            raise ValueError("dictionary key collision")
        if previous is not None and previous != node:
            raise ValueError("dictionary key collision")
        indexed[node.key] = node
    return indexed


DICTIONARY_NODES = _identity_nodes() + _alias_nodes() + _provider_nodes()
DICTIONARY_INDEX = _index(DICTIONARY_NODES)

LAYER_CORRESPONDENCES = (
    (
        "Nuclear hormone receptors",
        "working",
        "Nuclear receptor",
        "effective",
        "refinement",
        "Working and effective texts stay distinct. This is not an alias.",
    ),
)

EXCEPTION_REGISTRY = (
    ExceptionRecord(
        "live_gold_v13_absent",
        "BLOCKED",
        "Live Gold v13 Delta and parquet are absent from this checkout.",
    ),
    ExceptionRecord(
        "owner_registry_979_absent",
        "BLOCKED",
        "Owner CSV for the 979 registry is EXTERNAL_INPUT_REQUIRED.",
    ),
    ExceptionRecord(
        "appendix_a_absent",
        "BLOCKED",
        "Appendix A extract is absent; registry verification stays BLOCKED.",
    ),
    ExceptionRecord(
        "dependency_14658_open",
        "BLOCKED",
        "Issue #14658 remains open; ADR-068 axes already on main are the handoff used here.",
    ),
    ExceptionRecord(
        "research_proposal_outside_vocabulary",
        "HOLD",
        "A research proposal absent from the approved vocabulary is not a new class.",
    ),
    ExceptionRecord(
        "provider_type_name_historical",
        "EXPLAINED",
        "Provider Type_name strings stay historical and are not subclass aliases.",
    ),
)


def dictionary_size(version: str = DICTIONARY_VERSION) -> int:
    """Count current nodes. Aliases, holds and historical texts are separate."""
    return sum(
        1
        for node in DICTIONARY_NODES
        if node.key.version == version and node.status == "current"
    )


def lookup_node(key: LabelKey) -> DictionaryNode | None:
    """Return the node for one full key, or None."""
    return DICTIONARY_INDEX.get(key)


def resolve_label(
    *,
    source: str,
    layer: str,
    target_class: str,
    version: str,
    dimension_id: str | None,
    original_label: str,
) -> LabelResolution:
    """Resolve one label. Missing dimension or unknown text stays HOLD."""
    if not dimension_id:
        return _resolution(
            source,
            layer,
            target_class,
            version,
            "",
            original_label,
            None,
            "hold",
            "none",
            "missing_dimension",
        )
    if version != DICTIONARY_VERSION or not original_label:
        return _resolution(
            source,
            layer,
            target_class,
            version,
            dimension_id,
            original_label,
            None,
            "hold",
            "none",
            "unknown_version_or_empty_label",
        )
    key = LabelKey(source, layer, target_class, version, dimension_id, original_label)
    node = DICTIONARY_INDEX.get(key)
    if node is None:
        reason = _miss_reason(original_label, target_class, dimension_id)
        return _resolution(
            source,
            layer,
            target_class,
            version,
            dimension_id,
            original_label,
            None,
            "hold",
            "none",
            reason,
        )
    if node.status == "hold":
        return _resolution(
            source,
            layer,
            target_class,
            version,
            dimension_id,
            original_label,
            None,
            "hold",
            node.relation,
            "explained_hold",
        )
    return _resolution(
        source,
        layer,
        target_class,
        version,
        dimension_id,
        original_label,
        node.canonical_label,
        "resolved",
        node.relation,
        node.status,
    )


def _resolution(
    source: str,
    layer: str,
    target_class: str,
    version: str,
    dimension_id: str,
    original_label: str,
    canonical_label: str | None,
    status: str,
    relation: str,
    reason: str,
) -> LabelResolution:
    return LabelResolution(
        source,
        layer,
        target_class,
        version,
        dimension_id,
        original_label,
        canonical_label,
        status,
        relation,
        reason,
    )


def _miss_reason(original_label: str, target_class: str, dimension_id: str) -> str:
    same_class = [
        node
        for node in DICTIONARY_NODES
        if node.key.original_label == original_label and node.parent == target_class
    ]
    if same_class and all(node.key.dimension_id != dimension_id for node in same_class):
        return "dimension_mismatch"
    if any(
        node.key.original_label == original_label and node.parent != target_class
        for node in DICTIONARY_NODES
    ):
        return "incompatible_parent"
    return "unknown_label"


def normalize_assignments(
    rows: Sequence[Assignment],
) -> tuple[LabelResolution, ...]:
    """Normalize rows and return a stable order independent of input order."""
    resolved = [
        resolve_label(
            source=row.source,
            layer=row.layer,
            target_class=row.target_class,
            version=row.version,
            dimension_id=row.dimension_id,
            original_label=row.original_label,
        )
        for row in rows
    ]
    return tuple(
        sorted(
            resolved,
            key=lambda item: (
                item.source,
                item.layer,
                item.target_class,
                item.version,
                item.dimension_id,
                item.original_label,
                item.status,
                item.reason,
            ),
        )
    )


def specific_canonical(resolution: LabelResolution) -> str | None:
    """Return the specific canonical label, or None when the row does not count."""
    if resolution.status != "resolved" or resolution.canonical_label is None:
        return None
    key = LabelKey(
        resolution.source,
        resolution.layer,
        resolution.target_class,
        resolution.version,
        resolution.dimension_id,
        resolution.original_label,
    )
    node = DICTIONARY_INDEX.get(key)
    if node is None or not node.counts_as_specific:
        return None
    return resolution.canonical_label


def count_assignments(
    rows: Sequence[Assignment], version: str = DICTIONARY_VERSION
) -> AssignmentCounts:
    """Count unique (target, label) pairs and targets with a specific subclass."""
    pairs: set[tuple[str, str]] = set()
    targets: set[str] = set()
    for row in rows:
        resolution = resolve_label(
            source=row.source,
            layer=row.layer,
            target_class=row.target_class,
            version=row.version,
            dimension_id=row.dimension_id,
            original_label=row.original_label,
        )
        label = specific_canonical(resolution)
        if label is None:
            continue
        pairs.add((row.target_id, label))
        targets.add(row.target_id)
    return AssignmentCounts(dictionary_size(version), len(pairs), len(targets))


def label_sets_by_key(
    rows: Sequence[Assignment],
) -> dict[tuple[str, str, str, str, str, str], frozenset[str]]:
    """Group original labels by the five non-label key fields plus target id."""
    grouped: dict[tuple[str, str, str, str, str, str], set[str]] = {}
    for row in rows:
        key = (
            row.target_id,
            row.source,
            row.layer,
            row.target_class,
            row.version,
            row.dimension_id or "",
        )
        grouped.setdefault(key, set()).add(row.original_label)
    return {key: frozenset(labels) for key, labels in grouped.items()}


def reconcile_label_sets(
    observed: Sequence[Assignment], reference: Sequence[Assignment]
) -> tuple[tuple[str, str, str, str, str, str], ...]:
    """Return keys whose original-label sets differ. Aggregates are ignored."""
    left = label_sets_by_key(observed)
    right = label_sets_by_key(reference)
    keys = set(left) | set(right)
    mismatched = [key for key in sorted(keys) if left.get(key) != right.get(key)]
    return tuple(mismatched)


def observed_label_status(label: str) -> str:
    """Classify a bare observed string without inventing a dimension."""
    if any(node.key.original_label == label for node in DICTIONARY_NODES):
        return "mapped"
    return "hold"


def iter_nodes() -> Iterable[DictionaryNode]:
    """Yield dictionary nodes in insertion order."""
    return DICTIONARY_NODES


def collision_keys(
    nodes: Iterable[Mapping[str, str]],
) -> tuple[LabelKey, ...]:
    """Return full keys that map to more than one canonical label."""
    seen: dict[LabelKey, str] = {}
    collisions: list[LabelKey] = []
    for row in nodes:
        key = LabelKey(
            row["source"],
            row["layer"],
            row["target_class"],
            row["version"],
            row["dimension_id"],
            row["original_label"],
        )
        canonical = row["canonical_label"]
        previous = seen.get(key)
        if previous is None:
            seen[key] = canonical
        elif previous != canonical and key not in collisions:
            collisions.append(key)
    return tuple(collisions)
