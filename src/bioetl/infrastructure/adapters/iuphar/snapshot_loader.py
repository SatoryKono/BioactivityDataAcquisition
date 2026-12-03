"""Load pinned IUPHAR snapshots and offline candidates."""

from __future__ import annotations

from pathlib import Path

from iuphar_target_class.reference_annotations import ExactScopeReference

from ._manifest import (
    checked_bytes,
    checked_document,
    header,
    object_document,
    referenced_path,
    text,
)
from ._official_targets_csv import _read_export
from ._snapshot_family_names import _load_family_names
from ._snapshot_payloads import parse_target_payloads as parse_target_payloads
from .snapshot_candidate import verify_extended_snapshot_bundle
from .snapshot_candidate_base_loader import (
    attach_official_hgnc as attach_official_hgnc,
)
from .snapshot_candidate_base_loader import (
    load_snapshot_manifest as load_snapshot_manifest,
)
from .snapshot_candidate_loader import (
    LoadedIupharCandidate as LoadedIupharCandidate,
)
from .snapshot_candidate_loader import (
    load_extended_candidate as load_extended_candidate,
)
from .snapshot_candidate_review import ACQUISITION_TARGETS_SOURCE
from .snapshot_evidence import load_source_evidence
from .snapshot_models import (
    OUTPUT_NAMES as OUTPUT_NAMES,
)
from .snapshot_models import (
    REQUIRED_ACCEPTANCE_CHECKS as REQUIRED_ACCEPTANCE_CHECKS,
)
from .snapshot_models import (
    LoadedIupharProfile as LoadedIupharProfile,
)
from .snapshot_models import (
    LoadedIupharSnapshot as LoadedIupharSnapshot,
)
from .snapshot_reviewed_inputs import parse_extended_reviewed_inputs
from .supplemental_csv import (
    SupplementalCsv,
    SupplementalRecord,
    parse_supplemental_csv,
)

_TARGET_CSV = "_IUPHAR_target.csv"
_FAMILY_CSV = "_IUPHAR_family.csv"


def _reviewed_identity_valid(
    assertion: dict[str, object], source: str, record: SupplementalRecord
) -> bool:
    fields, tokens = record.fields, record.tokens
    identity_fields = {
        ("ensembl", "gene_id"): "ensembl_gene",
        ("entrez", "gene_id"): "entrez_gene",
        ("hgnc", "name"): "HGNC_NAME",
        ("gene", "gene_name"): "gene_name",
        ("gene", "synonym"): "synonyms",
    }
    scope = assertion["scope"]
    if not isinstance(scope, dict):
        raise ValueError("reviewed scope must be an object")
    field = identity_fields.get((scope["namespace"], scope["field"]))
    if source != _TARGET_CSV or field is None:
        return False
    values = tokens.get(field, (fields[field],))
    return (
        fields["target_id"] == assertion["target_id"] and assertion["value"] in values
    )


def _reviewed_row_valid(
    kind: str, assertion: dict[str, object], source: str, record: SupplementalRecord
) -> bool:
    fields, tokens = record.fields, record.tokens
    if kind == "identity_edges":
        return _reviewed_identity_valid(assertion, source, record)
    if kind == "memberships":
        if source == _TARGET_CSV:
            return bool(
                fields["target_id"] == assertion["target_id"]
                and fields["family_id"] == assertion["family_id"]
            )
        return (
            fields["family_id"] == assertion["family_id"]
            and assertion["target_id"] in tokens["target_id"]
        )
    if kind == "family_graph":
        return (
            source == _FAMILY_CSV
            and fields["family_id"] == assertion["child_family_id"]
            and assertion["parent_family_id"] in tokens["parent_family_id"]
        )
    return (
        source == _TARGET_CSV
        and fields["target_id"] == assertion["target_id"]
        and fields["Type_name"] == assertion["type_name"]
        and (fields["type_index"] or None) == assertion["type_index"]
    )


def _reviewed_record(
    assertion: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> tuple[str, SupplementalRecord]:
    provenance = assertion["provenance"]
    if not isinstance(provenance, dict):
        raise ValueError("reviewed provenance must be an object")
    source = provenance["source"]
    number = provenance["source_row"]
    if (
        not isinstance(source, str)
        or not isinstance(number, str)
        or not number.isascii()
        or not number.isdecimal()
        or str(int(number)) != number
    ):
        raise ValueError("review source row must be a positive record number")
    index = int(number) - 1
    if source not in parsed or index < 0 or index >= len(parsed[source].records):
        raise ValueError("review source row does not exist")
    return source, parsed[source].records[index]


def _validate_reviewed_rows(raw: bytes, parsed: dict[str, SupplementalCsv]) -> None:
    """Bind supported reviewed relations to the exact cited data record.

    Taxon, entity and component are review scope, not columns in these CSVs;
    source row verification does not independently establish that scope.
    """
    doc = object_document(raw)
    if doc["coverage"] or doc["ledger"]:
        raise ValueError(
            "coverage and ledger relations cannot be verified from CSV rows"
        )
    for kind in ("identity_edges", "memberships", "family_graph", "type_assertions"):
        assertions = doc[kind]
        if not isinstance(assertions, list):
            raise ValueError("reviewed relations must be a list")
        for assertion in assertions:
            if not isinstance(assertion, dict):
                raise ValueError("reviewed relation must be an object")
            source, record = _reviewed_record(assertion, parsed)
            if not _reviewed_row_valid(kind, assertion, source, record):
                raise ValueError(
                    f"{kind} differs from its pinned source row or is unsupported"
                )


def _validate_candidate_reference_rows(
    candidate_path: Path, candidate_hash: str, snapshot: LoadedIupharSnapshot
) -> None:
    """Check candidate decisions against records before using them as a reference."""
    root = candidate_path.parent
    bundle = verify_extended_snapshot_bundle(root, candidate_hash)
    review = object_document(bundle.files["reviewed-inputs.json"])
    if review["coverage"] or review["ledger"]:
        raise ValueError("candidate coverage and ledger need separately verified proof")
    parsed = {
        name: parse_supplemental_csv(bundle.files[f"sources/reviewed/{name}"], name)
        for name in (_TARGET_CSV, _FAMILY_CSV)
    }
    acquisition, acquisition_hash = referenced_path(
        root, snapshot.manifest["acquisition"]
    )
    coverage, coverage_hash = referenced_path(root, snapshot.manifest["coverage"])
    evidence = load_source_evidence(
        acquisition, acquisition_hash, coverage, coverage_hash
    )
    raw = evidence.raw_artifacts.get("targets_csv")
    if raw is None:
        raise ValueError("candidate acquisition targets are missing")
    official = _read_export(raw, evidence.provider_release)
    _validate_candidate_assertions(review, parsed, official)
    _validate_candidate_family_names(review, parsed, official)
    _validate_candidate_type_pairs(review, parsed)


def _validate_candidate_assertions(
    review: dict[str, object],
    parsed: dict[str, SupplementalCsv],
    official: list[dict[str, str]],
) -> None:
    """Validate each reviewed relation against its own source and scope."""
    for kind in ("identity_edges", "memberships", "family_graph", "type_assertions"):
        assertions = review[kind]
        if not isinstance(assertions, list):
            raise ValueError("reviewed relations must be a list")
        for assertion in assertions:
            if not isinstance(assertion, dict):
                raise ValueError("reviewed relation must be an object")
            provenance = assertion.get("provenance")
            if not isinstance(provenance, dict):
                raise ValueError("reviewed provenance must be an object")
            if provenance.get("source") == ACQUISITION_TARGETS_SOURCE:
                _validate_official_candidate_assertion(
                    kind, assertion, official, assertions, review["identity_edges"]
                )
            else:
                _validate_supplemental_candidate_assertion(kind, assertion, parsed)


def _validate_official_candidate_assertion(
    kind: str,
    assertion: dict[str, object],
    official: list[dict[str, str]],
    assertions: list[dict[str, object]],
    identities: object,
) -> None:
    if kind == "identity_edges":
        valid = _official_identity_valid(assertion, official, assertions)
    elif kind == "memberships":
        valid = _official_membership_valid(assertion, official, assertions, identities)
    else:
        valid = False
    if not valid:
        raise ValueError(f"{kind} differs from its pinned official rows or scope")


def _validate_supplemental_candidate_assertion(
    kind: str, assertion: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> None:
    if kind == "identity_edges":
        raise ValueError(
            "supplemental identities need separate scope and collision proof"
        )
    if kind in {"memberships", "type_assertions"} and (
        assertion.get("taxon"),
        assertion.get("entity"),
        assertion.get("component"),
    ) != (None, "target", None):
        raise ValueError("supplemental annotations need separate scope proof")
    source, record = _reviewed_record(assertion, parsed)
    if not _reviewed_row_valid(kind, assertion, source, record):
        raise ValueError(f"{kind} differs from its pinned source row")


def _validate_candidate_family_names(
    review: dict[str, object],
    parsed: dict[str, SupplementalCsv],
    official: list[dict[str, str]],
) -> None:
    hashes = {name: source.sha256 for name, source in parsed.items()}
    names = review["family_definitions"]
    limits = review["limits"]
    if (
        not isinstance(names, list)
        or not isinstance(limits, dict)
        or type(limits.get("max_records")) is not int
        or len(names) > limits["max_records"]
    ):
        raise ValueError("invalid candidate family name dictionary")
    supplemental_names: list[object] = []
    for item in names:
        if not isinstance(item, dict) or not isinstance(item.get("provenance"), dict):
            raise ValueError("invalid candidate family name provenance")
        if item["provenance"].get("source") == ACQUISITION_TARGETS_SOURCE:
            row = _official_record(item, official)
            if row is None or (item.get("family_id"), item.get("name")) != (
                row.get("Family id"),
                row.get("Family name"),
            ):
                raise ValueError("family name differs from its pinned official row")
        else:
            supplemental_names.append(item)
    _load_family_names(supplemental_names, hashes, parsed)


def _validate_candidate_type_pairs(
    review: dict[str, object], parsed: dict[str, SupplementalCsv]
) -> None:
    pairs = review["type_pairs"]
    if not isinstance(pairs, list):
        raise ValueError("candidate type pairs must be a list")
    for pair in pairs:
        if not isinstance(pair, dict):
            raise ValueError("candidate type pair must be an object")
        _, record = _reviewed_record(pair, parsed)
        if (record.fields["Type_name"], record.fields["type_index"]) != (
            pair["type_name"],
            pair["type_index"],
        ):
            raise ValueError("type pair differs from its pinned source row")


def _official_record(
    assertion: dict[str, object], rows: list[dict[str, str]]
) -> dict[str, str] | None:
    provenance = assertion.get("provenance")
    if not isinstance(provenance, dict):
        return None
    number = provenance.get("source_row")
    if (
        not isinstance(number, str)
        or not number.isascii()
        or not number.isdecimal()
        or str(int(number)) != number
        or not 1 <= int(number) <= len(rows)
    ):
        return None
    return rows[int(number) - 1]


def _official_identity_valid(
    assertion: dict[str, object],
    rows: list[dict[str, str]],
    assertions: list[dict[str, object]],
) -> bool:
    """Support only a human target-level Ensembl edge from the official export."""
    row = _official_record(assertion, rows)
    if row is None:
        return False
    value = assertion.get("value")
    if not isinstance(value, str) or not value:
        return False
    occurrences = [
        item for item in rows if value in item.get("Human Ensembl Gene", "").split("|")
    ]
    declared = {
        item.get("target_id")
        for item in assertions
        if isinstance(item, dict)
        and item.get("scope") == assertion.get("scope")
        and item.get("value") == value
        and isinstance(item_provenance := item.get("provenance"), dict)
        and item_provenance.get("source") == ACQUISITION_TARGETS_SOURCE
    }
    return bool(
        assertion.get("scope")
        == {
            "namespace": "ensembl",
            "field": "gene_id",
            "taxon": "9606",
            "entity": "target",
            "component": None,
        }
        and row.get("Target id") == assertion.get("target_id")
        and not row.get("Subunit id")
        and not row.get("Subunit name")
        and value in row.get("Human Ensembl Gene", "").split("|")
        and all(
            item.get("Target id") in declared
            and not item.get("Subunit id")
            and not item.get("Subunit name")
            for item in occurrences
        )
    )


def _official_membership_valid(
    assertion: dict[str, object],
    rows: list[dict[str, str]],
    memberships: list[dict[str, object]],
    identities: object,
) -> bool:
    """Require a human protein identity and every source family for the target."""
    row = _official_record(assertion, rows)
    if row is None or not isinstance(identities, list):
        return False
    target = assertion.get("target_id")
    if (
        (assertion.get("taxon"), assertion.get("entity"), assertion.get("component"))
        != ("9606", "protein", None)
        or row.get("Target id") != target
        or row.get("Family id") != assertion.get("family_id")
        or not row.get("Family id")
        or not row.get("Human protein RefSeq")
        or row.get("Subunit id")
        or row.get("Subunit name")
    ):
        return False
    genes = row.get("Human Ensembl Gene", "").split("|")
    if not any(
        isinstance(identity, dict)
        and identity.get("target_id") == target
        and identity.get("value") in genes
        and isinstance(identity.get("provenance"), dict)
        and identity["provenance"].get("source") == ACQUISITION_TARGETS_SOURCE
        for identity in identities
    ):
        return False
    relevant = [item for item in rows if item.get("Target id") == target]
    declared = {
        item.get("family_id")
        for item in memberships
        if item.get("target_id") == target
        and (item.get("taxon"), item.get("entity"), item.get("component"))
        == ("9606", "protein", None)
        and isinstance(provenance := item.get("provenance"), dict)
        and provenance.get("source") == ACQUISITION_TARGETS_SOURCE
    }
    return bool(relevant) and all(
        not item.get("Subunit id")
        and not item.get("Subunit name")
        and item.get("Family id")
        and item.get("Family id") in declared
        for item in relevant
    )


def _load_candidate_reference(
    doc: dict[str, object], root: Path, snapshot: LoadedIupharSnapshot
) -> ExactScopeReference:
    if set(doc) != {
        "artifact",
        "schema_version",
        "snapshot_id",
        "snapshot_manifest_sha256",
        "candidate",
    }:
        raise ValueError("invalid candidate reference bundle fields")
    if (
        text(doc, "snapshot_id") != snapshot.snapshot.snapshot_id
        or doc.get("snapshot_manifest_sha256") != snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("reference bundle belongs to a different snapshot")
    candidate_path, candidate_hash = referenced_path(root, doc["candidate"])
    candidate = load_extended_candidate(candidate_path, candidate_hash)
    if (
        candidate.base.snapshot_manifest_sha256 != snapshot.snapshot_manifest_sha256
        or candidate.base.snapshot.snapshot_id != snapshot.snapshot.snapshot_id
    ):
        raise ValueError("candidate reference belongs to a different snapshot")
    if candidate.admission_policy.status != "APPROVED":
        raise ValueError("candidate reference requires an approved policy")
    reference = candidate.to_exact_scope_reference()
    _validate_candidate_reference_rows(candidate_path, candidate_hash, candidate.base)
    if {item.family_id for item in reference.catalog.memberships} - {
        item.family_id for item in reference.family_names
    }:
        raise ValueError("accepted family name dictionary is incomplete")
    return reference


def load_reference_bundle(
    path: Path, expected_sha256: str, *, snapshot: LoadedIupharSnapshot
) -> ExactScopeReference:
    """Load a pinned exact-scope bundle; verified source bytes are not approval.

    Bundle v1 pins reviewed inputs directly; v2 pins a verified candidate and
    rechecks its reviewed facts against the source records before projection.
    The profile and its acceptance receipt independently bind this bundle hash.
    """
    path = path.resolve()
    doc = checked_document(path, expected_sha256)
    header(doc, "bioetl_iuphar_exact_scope_reference", versions=(1, 2))
    if doc["schema_version"] == 2:
        return _load_candidate_reference(doc, path.parent, snapshot)
    if set(doc) != {
        "artifact",
        "schema_version",
        "snapshot_id",
        "snapshot_manifest_sha256",
        "dictionary_version",
        "reviewed_inputs",
        "sources",
        "family_names",
    }:
        raise ValueError("invalid exact-scope reference bundle fields")
    if (
        text(doc, "snapshot_id") != snapshot.snapshot.snapshot_id
        or doc.get("snapshot_manifest_sha256") != snapshot.snapshot_manifest_sha256
    ):
        raise ValueError("reference bundle belongs to a different snapshot")
    refs = doc.get("sources")
    if not isinstance(refs, dict) or set(refs) != {
        _TARGET_CSV,
        _FAMILY_CSV,
    }:
        raise ValueError("reference bundle requires both supplemental sources")
    sources = {}
    hashes = {}
    parsed = {}
    for name, ref in refs.items():
        source_path, digest = referenced_path(path.parent, ref)
        sources[name] = checked_bytes(source_path, digest)
        hashes[name] = digest
        parsed[name] = parse_supplemental_csv(sources[name], name)
    review_path, review_hash = referenced_path(path.parent, doc.get("reviewed_inputs"))
    review_raw = checked_bytes(review_path, review_hash)
    catalog = parse_extended_reviewed_inputs(review_raw, sources=sources)
    _validate_reviewed_rows(review_raw, parsed)
    raw_names = doc.get("family_names")
    if not isinstance(raw_names, list) or len(raw_names) > catalog.limits.max_records:
        raise ValueError("invalid family name dictionary")
    names = _load_family_names(raw_names, hashes, parsed)
    if {item.family_id for item in catalog.memberships} - {
        item.family_id for item in names
    }:
        raise ValueError("accepted family name dictionary is incomplete")
    return ExactScopeReference(
        snapshot.snapshot.snapshot_id,
        text(doc, "dictionary_version"),
        catalog,
        tuple(names),
    )


__all__ = [
    "OUTPUT_NAMES",
    "REQUIRED_ACCEPTANCE_CHECKS",
    "LoadedIupharCandidate",
    "LoadedIupharProfile",
    "LoadedIupharSnapshot",
    "load_extended_candidate",
    "load_reference_bundle",
    "load_snapshot_manifest",
    "parse_target_payloads",
]
