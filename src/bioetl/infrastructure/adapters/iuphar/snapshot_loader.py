"""Load pinned IUPHAR snapshots and offline candidates."""

from __future__ import annotations

from pathlib import Path

from iuphar_target_class.reference_annotations import ExactScopeReference, FamilyName

from ._manifest import (
    checked_bytes,
    checked_document,
    header,
    object_document,
    referenced_path,
    text,
)
from ._snapshot_extended_review import _provenance
from ._snapshot_payloads import parse_target_payloads as parse_target_payloads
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


def load_reference_bundle(
    path: Path, expected_sha256: str, *, snapshot: LoadedIupharSnapshot
) -> ExactScopeReference:
    """Load a pinned exact-scope bundle; verified source bytes are not approval.

    Bundle v1 pins the base snapshot hash and ID, a v2 reviewed-input document,
    both supplemental source files, and source-row-bound family-name decisions.
    The profile and its acceptance receipt independently bind this bundle hash.
    """
    path = path.resolve()
    doc = checked_document(path, expected_sha256)
    header(doc, "bioetl_iuphar_exact_scope_reference", versions=(1,))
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


def _load_family_names(
    raw_names: list[object], hashes: dict[str, str], parsed: dict[str, SupplementalCsv]
) -> list[FamilyName]:
    names = []
    for row in raw_names:
        if not isinstance(row, dict) or set(row) != {"family_id", "name", "provenance"}:
            raise ValueError("invalid family name record")
        raw_provenance = row["provenance"]
        provenance = _provenance(raw_provenance, hashes)
        if not isinstance(raw_provenance, dict):
            raise ValueError("invalid family name provenance")
        source = text(raw_provenance, "source")
        if source != _FAMILY_CSV:
            raise ValueError("family name must refer to the pinned family source")
        number = provenance.source_row
        if not number.isascii() or not number.isdecimal() or str(int(number)) != number:
            raise ValueError("family name source row must be a positive record number")
        index = int(number) - 1
        records = parsed[source].records
        family_id, name = text(row, "family_id"), text(row, "name")
        if (
            index < 0
            or index >= len(records)
            or records[index].fields["family_id"] != family_id
            or records[index].fields["family_name"] != name
        ):
            raise ValueError("family name differs from its pinned source row")
        names.append(FamilyName(family_id, name, provenance))
    return names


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
