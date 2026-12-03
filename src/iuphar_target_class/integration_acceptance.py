"""Execute source-bound offline reference acceptance without rewriting history.

PASS qualifies only the supplied reviewed cases and integration occurrence. It
never asserts broad biological accuracy or upgrades the historical TC reports.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import NotRequired, TypedDict, cast

from .bioetl_input import target_input_eligibility
from .effective_policy import REVIEWED_CLASS_RULE
from .exact_scope_reference import parse_exact_scope_reference
from .identifier_roles import EXTENDED_POLICY_CAPABILITIES, EXTENDED_POLICY_VERSION
from .matching import (
    ENSEMBL_GENE,
    ENTREZ_GENE,
    EXACT_NAME,
    EXACT_SYNONYM,
    GENE_NAME,
    HGNC,
    HGNC_NAME,
)
from .models import ClassificationResult, RawTargetRow, RunProvenance
from .pipeline import BatchResult, IndexedSnapshot, RowResult, classify_batch
from .pipeline_acceptance import (
    AdmittedCohort,
    SourceImport,
    VolumePlan,
    load_admitted_cohort,
)
from .pipeline_io import (
    BIOETL_TARGET_KERNEL_CSV_V1,
    BIOETL_TARGET_KERNEL_CSV_V2,
    render_batch,
)
from .pipeline_proof import (
    PipelineExecutionBinding,
    execution_semantics,
    verify_stored_pipeline_proof,
)
from .policy import VOLUME_TEST_SECONDS
from .reference_annotations import ExactScopeReference
from .reference_catalog import Membership, Provenance, TypeAssertion
from .reference_coverage import (
    EXTENDED_REFERENCE_FIELDS,
    SUPPORTED_REFERENCE_FIELDS,
    validate_executed_reference_coverage,
    validate_reference_coverage_receipt,
    validate_reference_specification,
)
from .stage0.io import canonical_json_bytes, sha256_bytes, sha256_file

CHECKS = (
    "stage0_admission",
    "reference_cases",
    "evidence_integrity",
    "semantic_determinism",
    "pipeline_integration",
)
_EXPECTED_FIELDS = frozenset(
    {
        "match_status",
        "matched_target_id",
        "iuphar_class",
        "local_class",
        "effective_class",
        "effective_source",
        "decision_status",
        "iuphar_annotation_status",
    }
)


class _SourceReference(TypedDict):
    path: str
    sha256: str


class _ReferenceCase(TypedDict):
    input_row_id: str
    source_references: list[_SourceReference]
    expected: dict[str, object]
    reference_status: NotRequired[str]


class _SourceImportSpec(TypedDict):
    source_path: str
    format_version: str
    target_kind: str


class _ReferenceSpecification(TypedDict):
    """Shape of the pinned reference document at the JSON boundary."""

    artifact: str
    schema_version: int
    reviewer_reference: str
    approval_reference: str
    environment: str
    snapshot_manifest_sha256: str
    stage0_manifest_sha256: str
    selected_source_paths: list[str]
    expected_rows: int
    source_imports: NotRequired[list[_SourceImportSpec]]
    cases: list[_ReferenceCase]
    cohort_manifest_sha256: NotRequired[str]
    conversion_ledger_sha256: NotRequired[str]
    scope_declaration: NotRequired[dict[str, object]]
    reference_matrix: NotRequired[dict[str, object]]
    normalization_version: NotRequired[str]
    rules_version: NotRequired[str]
    classification_schema_version: NotRequired[str]
    taxonomy_scope: NotRequired[list[str]]


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class IntegrationAcceptanceRequest:
    """Explicit pinned inputs; no current/latest fallback is permitted.

    For bundles, the reference and executing snapshot must come from the
    source-verifying public loader. Their matching bytes alone cannot prove that
    a reviewed assertion matches its cited supplemental CSV record.
    """

    stage0_manifest: Path
    expected_labels: Path
    expected_labels_sha256: str
    snapshot_manifest_sha256: str
    provenance: RunProvenance
    run_id: str
    pipeline_proof: Path | None = None
    pipeline_report: Path | None = None
    species_taxon_ids: frozenset[str] | None = None
    extended_reference_bytes: bytes | None = None
    require_extended_reference: bool = False
    shadow_profile_bytes: bytes | None = None
    reference_bundle_bytes: bytes | None = None
    bundle_review_bytes: bytes | None = None
    bundle_reference: ExactScopeReference | None = None

    @property
    def extended_reference(self) -> ExactScopeReference | None:
        """Resolve either a loaded V33 bundle or an immutable legacy overlay."""
        if self.bundle_reference is not None:
            if self.extended_reference_bytes is not None:
                raise ValueError("profile cannot mix a reference bundle and an overlay")
            return self.bundle_reference
        if self.extended_reference_bytes is None:
            return None
        if not isinstance(self.extended_reference_bytes, bytes):
            raise ValueError("exact-scope reference must be immutable bytes")

        document = json.loads(
            self.extended_reference_bytes, object_pairs_hook=_unique_pairs
        )
        if not isinstance(document, dict):
            raise ValueError("exact-scope reference must be an object")
        return parse_exact_scope_reference(document)


def _verify_bundle_review_pin(
    bundle: dict[str, object],
    review: dict[str, object],
    review_bytes: bytes,
    snapshot_sha256: str,
) -> None:
    review_pin = bundle.get("reviewed_inputs")
    if (
        not isinstance(review_pin, dict)
        or review_pin.get("sha256") != sha256_bytes(review_bytes)
        or bundle.get("snapshot_manifest_sha256") != snapshot_sha256
        or review.get("artifact") != "bioetl_iuphar_reviewed_inputs"
        or type(review.get("schema_version")) is not int
        or review.get("schema_version") != 2
    ):
        raise ValueError("reference bundle review or snapshot digest mismatch")


def _reviewed_bundle_reference(
    review: dict[str, object], reference: ExactScopeReference | None
) -> ExactScopeReference:
    if (
        any(review.get(key) != [] for key in ("coverage", "ledger"))
        or reference is None
        or reference.catalog.coverage
        or reference.catalog.ledger
    ):
        raise ValueError("reference bundle contains facts outside reviewed scope")
    return reference


def _verify_bundle_facts(request: IntegrationAcceptanceRequest) -> None:
    """Bind loaded facts to pinned documents; the loader verifies source rows."""
    if not isinstance(request.reference_bundle_bytes, bytes) or not isinstance(
        request.bundle_review_bytes, bytes
    ):
        raise ValueError("reference bundle requires immutable reviewed-input bytes")
    bundle = json.loads(request.reference_bundle_bytes, object_pairs_hook=_unique_pairs)
    review = json.loads(request.bundle_review_bytes, object_pairs_hook=_unique_pairs)
    if not isinstance(bundle, dict) or not isinstance(review, dict):
        raise ValueError("reference bundle and review must be objects")
    _verify_bundle_review_pin(
        bundle, review, request.bundle_review_bytes, request.snapshot_manifest_sha256
    )
    reference = _reviewed_bundle_reference(review, request.bundle_reference)
    projected = parse_exact_scope_reference(
        {
            "artifact": bundle.get("artifact"),
            "schema_version": bundle.get("schema_version"),
            "snapshot_id": bundle.get("snapshot_id"),
            "dictionary_version": bundle.get("dictionary_version"),
            "family_names": bundle.get("family_names"),
            "memberships": review.get("memberships"),
            "type_assertions": review.get("type_assertions"),
            "limits": review.get("limits"),
        }
    )
    without_relations = replace(
        reference,
        catalog=replace(reference.catalog, identity_edges=(), family_graph=()),
    )
    if projected != without_relations:
        raise ValueError("reference bundle differs from its pinned facts")
    _verify_bundle_relations(bundle, review, reference)


def _valid_bundle_pin(source: object, pin: object) -> bool:
    return bool(
        isinstance(source, dict)
        and isinstance(pin, str)
        and len(pin) == 64
        and all(char in "0123456789abcdef" for char in pin)
        and source.get("sha256") == pin
    )


def _bundle_source_pins(
    bundle: dict[str, object], review: dict[str, object]
) -> dict[str, str]:
    target_source, family_source = "_IUPHAR_target.csv", "_IUPHAR_family.csv"
    sources, pins = bundle.get("sources"), review.get("source_sha256")
    if (
        not isinstance(sources, dict)
        or set(sources) != {target_source, family_source}
        or not isinstance(pins, dict)
        or set(pins) != set(sources)
    ):
        raise ValueError("reference bundle source pins differ from reviewed inputs")
    for name, pin in pins.items():
        if not _valid_bundle_pin(sources[name], pin):
            raise ValueError("reference bundle source pins differ from reviewed inputs")
    return pins


def _pinned_relation_rows(
    rows: object, source_name: str, source_hash: str
) -> set[bytes]:
    if not isinstance(rows, list):
        raise ValueError("reviewed relations must be a list")
    pinned = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("provenance"), dict):
            raise ValueError("reviewed relation provenance must be an object")
        provenance = row["provenance"]
        if (
            provenance.get("source") != source_name
            or provenance.get("source_hash") != source_hash
        ):
            raise ValueError("reviewed relation references an unpinned source")
        pinned.add(
            canonical_json_bytes(
                {
                    **row,
                    "provenance": {
                        key: value
                        for key, value in provenance.items()
                        if key != "source"
                    },
                }
            )
        )
    return pinned


def _verify_bundle_relations(
    bundle: dict[str, object], review: dict[str, object], reference: ExactScopeReference
) -> None:
    """Compare all relation fields, including provenance, with the loaded catalog.

    The request does not carry supplemental CSV bytes. Source-row validation is
    therefore the public loader's responsibility, not a consequence of hashes.
    """
    pins = _bundle_source_pins(bundle, review)

    for kind, source_name in (
        ("identity_edges", "_IUPHAR_target.csv"),
        ("family_graph", "_IUPHAR_family.csv"),
    ):
        pinned = _pinned_relation_rows(review.get(kind), source_name, pins[source_name])
        loaded = {
            canonical_json_bytes(asdict(item))
            for item in getattr(reference.catalog, kind)
        }
        if pinned != loaded:
            raise ValueError("reference bundle differs from its pinned facts")


def _verified_labels(request: IntegrationAcceptanceRequest) -> _ReferenceSpecification:
    raw = request.expected_labels.read_bytes()
    if sha256_bytes(raw) != request.expected_labels_sha256:
        raise ValueError("expected-label digest mismatch")
    loaded = json.loads(raw)
    if not isinstance(loaded, dict):
        raise ValueError("reference specification must be a JSON object")
    spec = cast("_ReferenceSpecification", loaded)
    version = spec.get("schema_version")
    if (
        spec.get("artifact") != "bioetl_iuphar_reference_cases"
        or type(version) is not int
        or version not in {1, 2, 3}
        or not spec.get("reviewer_reference")
        or not spec.get("approval_reference")
        or not spec.get("environment")
    ):
        raise ValueError("missing reviewed, versioned reference-case specification")
    if spec.get("snapshot_manifest_sha256") != request.snapshot_manifest_sha256:
        raise ValueError("reference cases belong to another snapshot")
    return spec


def _volume_plan(spec: _ReferenceSpecification) -> VolumePlan:
    return VolumePlan(
        manifest_sha256=spec["stage0_manifest_sha256"],
        selected_source_paths=tuple(spec["selected_source_paths"]),
        expected_rows=spec["expected_rows"],
        approval_reference=spec["approval_reference"],
        environment=spec["environment"],
        source_imports=tuple(
            SourceImport(**item) for item in spec.get("source_imports", [])
        ),
    )


def _check_cases(batch: BatchResult, spec: _ReferenceSpecification, root: Path) -> None:
    results = {row.result.input_row_id: row for row in batch.rows}
    cases = spec.get("cases", [])
    identities = [case["input_row_id"] for case in cases]
    if not cases or len(set(identities)) != len(identities):
        raise ValueError("reference cases must have distinct row identities")
    for case in cases:
        version = spec["schema_version"]
        allowed = _EXPECTED_FIELDS if version == 1 else SUPPORTED_REFERENCE_FIELDS
        if version == 3:
            allowed = EXTENDED_REFERENCE_FIELDS
        row = results.get(case["input_row_id"])
        _check_reference_case(
            case,
            row.result if row else None,
            root,
            allowed,
            match_methods=row.match_methods if row else None,
        )


def _check_reference_sources(references: list[_SourceReference], root: Path) -> None:
    """Bind reviewed source files to the reference specification directory."""
    for reference in references:
        path = (root / reference["path"]).resolve()
        if not path.is_relative_to(root.resolve()) or path.is_symlink():
            raise ValueError("reference source escapes its specification root")
        if sha256_file(path) != reference["sha256"]:
            raise ValueError("reference source digest mismatch")


def _check_reference_case(
    case: _ReferenceCase,
    actual: ClassificationResult | None,
    root: Path,
    allowed_fields: frozenset[str] = _EXPECTED_FIELDS,
    *,
    match_methods: tuple[str, ...] | None = None,
) -> None:
    """Compare one source-backed expectation with the executed row result."""
    references = case.get("source_references", [])
    expected = case.get("expected", {})
    if not references or not expected or not set(expected).issubset(allowed_fields):
        raise ValueError("each reference case needs reviewed source proof and outcomes")
    _check_reference_sources(references, root)
    if actual is None:
        raise ValueError("reference case is outside the admitted cohort")
    for field, value in expected.items():
        observed = match_methods if field == "match_methods" else getattr(actual, field)
        if field == "match_methods" and match_methods is None:
            raise ValueError("reference case requires match methods")
        if canonical_json_bytes(observed) != canonical_json_bytes(value):
            raise AssertionError(
                f"reference mismatch: {case['input_row_id']} / {field}"
            )


def _check_evidence_ownership(row: RowResult) -> None:
    if any(
        item.input_row_id != row.result.input_row_id for item in row.evidence.records
    ):
        raise AssertionError("evidence belongs to another input row")
    if any(item.run_id != row.evidence.run_id for item in row.evidence.records):
        raise AssertionError("evidence belongs to another run")


def _check_row_evidence(row: RowResult, run_id: str) -> None:
    if row.evidence.run_id != run_id:
        raise AssertionError("evidence table belongs to another run")
    ids = {item.evidence_id for item in row.evidence.records}
    if len(ids) != len(row.evidence.records):
        raise AssertionError("duplicate evidence references")
    wanted = {*row.result.match_evidence_ids, *row.result.local_evidence_ids}
    if not wanted.issubset(ids):
        raise AssertionError("classification has dangling evidence references")
    if row.result.iuphar_class and not row.annotation:
        raise AssertionError("direct class has no frozen provider annotation")
    _check_evidence_ownership(row)


def _check_evidence(batch: BatchResult, run_id: str) -> None:
    for row in batch.rows:
        _check_row_evidence(row, run_id)


def verify_pipeline_proof(
    path: Path,
    snapshot_sha256: str,
    pipeline_report: Path | None = None,
    *,
    provenance: RunProvenance | None = None,
    expected_row_ids: tuple[str, ...] | None = None,
    expected_execution: tuple[PipelineExecutionBinding, ...] | None = None,
    expected_profile_sha256: str | None = None,
) -> str:
    """Require a verified row-store occurrence and its source-bound run report."""
    if provenance is None:
        raise ValueError("pipeline proof requires expected executed version identities")
    return verify_stored_pipeline_proof(
        path,
        snapshot_sha256,
        pipeline_report,
        provenance,
        expected_row_ids=expected_row_ids,
        expected_execution=expected_execution,
        expected_profile_sha256=expected_profile_sha256,
    )


def run_integration_acceptance(
    request: IntegrationAcceptanceRequest,
    *,
    snapshot: IndexedSnapshot,
    output_dir: Path,
    clock: Callable[[], float] = perf_counter,
) -> Mapping[str, object]:
    """Run full frozen cohort, compare reviewed cases and preserve a new receipt."""
    resolved_output = output_dir.expanduser().resolve(strict=False)
    output_root = resolved_output.parent
    relative_output = resolved_output.relative_to(output_root)
    if output_root == resolved_output or any(
        part in {"..", "."} for part in relative_output.parts
    ):
        raise ValueError("acceptance output escapes its parent directory")
    output_dir = output_root.joinpath(*relative_output.parts)
    output_dir.mkdir(parents=True, exist_ok=False)
    checks = dict.fromkeys(CHECKS, "NOT_RUN")
    receipt: dict[str, object] = {
        "artifact": "bioetl_iuphar_acceptance",
        "schema_version": 1,
        "scope": "offline_target_integration",
        "status": "BLOCKED_INPUT",
        "run_id": request.run_id,
        "checks": checks,
        "snapshot_manifest_sha256": request.snapshot_manifest_sha256,
        "expected_labels_sha256": request.expected_labels_sha256,
        "reference_cases_accepted": False,
        "biological_accuracy_accepted": False,
        "normalization_version": request.provenance.normalization_version,
        "rules_version": request.provenance.rules_version,
        "classification_schema_version": request.provenance.schema_version,
        "matching_policy_version": request.provenance.matching_policy_version,
    }
    try:
        _execute_acceptance(request, snapshot, output_dir, clock, receipt, checks)
    except (OSError, ValueError, KeyError, TypeError) as error:
        receipt["reason"] = str(error)
    except AssertionError as error:
        receipt.update(status="FAIL", reason=str(error))
    (output_dir / "acceptance.json").write_bytes(canonical_json_bytes(receipt))
    return receipt


def _record_shadow_receipt_pin(
    shadow: dict[str, object], receipt: dict[str, object]
) -> None:
    reference_receipt = shadow.get("reference_receipt")
    if reference_receipt is not None:
        if not isinstance(reference_receipt, dict) or not isinstance(
            reference_receipt.get("sha256"), str
        ):
            raise ValueError("invalid shadow profile reference receipt pin")
        receipt["reference_pins"] = {"reference_receipt": reference_receipt["sha256"]}


def _require_snapshot_species_scope(
    reference: ExactScopeReference, snapshot: IndexedSnapshot
) -> None:
    """Reject scoped facts whose target/taxon pair is absent from the snapshot.

    Presence is necessary, not proof that a supplemental relationship is true.
    """
    pairs = {
        (target.target_id, target.species)
        for target in snapshot.catalog
        if target.species is not None
    }
    facts = (
        *(
            (edge.target_id, edge.scope.taxon)
            for edge in reference.catalog.identity_edges
        ),
        *((item.target_id, item.taxon) for item in reference.catalog.memberships),
        *((item.target_id, item.taxon) for item in reference.catalog.type_assertions),
    )
    if any(taxon is None or (target, taxon) not in pairs for target, taxon in facts):
        raise ValueError("reference target/taxon is absent from the pinned snapshot")


def _verify_executing_bundle(
    request: IntegrationAcceptanceRequest,
    snapshot: IndexedSnapshot,
    spec: _ReferenceSpecification,
    reference: ExactScopeReference,
    shadow: dict[str, object],
    receipt: dict[str, object],
) -> None:
    _verify_bundle_facts(request)
    if (
        request.provenance.schema_version != "3.3.0"
        or request.provenance.matching_policy_version != EXTENDED_POLICY_VERSION
        or snapshot.reference_catalog != reference.catalog
    ):
        raise ValueError("reference bundle differs from the executing profile")
    _require_snapshot_species_scope(reference, snapshot)
    if any((reference.catalog.coverage, reference.catalog.ledger)):
        raise ValueError("reference bundle contains facts outside reviewed scope")
    for case in spec.get("cases", []):
        if case.get("reference_status") == "real_reference" and not isinstance(
            case.get("expected", {}).get("match_methods"), list
        ):
            raise ValueError("extended reference cases require match methods")
    _record_shadow_receipt_pin(shadow, receipt)


def _acceptance_reference_bytes(
    request: IntegrationAcceptanceRequest, spec: _ReferenceSpecification
) -> bytes | None:
    if spec["schema_version"] == 3 and request.extended_reference is None:
        raise ValueError(
            "schema 3 acceptance requires an extended reference for the snapshot"
        )
    if (request.reference_bundle_bytes is None) != (request.bundle_reference is None):
        raise ValueError(
            "reference bundle bytes and loaded reference are both required"
        )
    return (
        request.reference_bundle_bytes
        if request.reference_bundle_bytes is not None
        else request.extended_reference_bytes
    )


def _shadow_reference(
    request: IntegrationAcceptanceRequest, spec: _ReferenceSpecification, raw: bytes
) -> tuple[dict[str, object], str, bytes]:
    if spec["schema_version"] != 3:
        raise ValueError("exact-scope overlay requires schema 3 reference cases")
    if not isinstance(request.shadow_profile_bytes, bytes):
        raise ValueError(
            "exact-scope acceptance requires immutable shadow profile bytes"
        )
    shadow = json.loads(request.shadow_profile_bytes, object_pairs_hook=_unique_pairs)
    is_bundle = request.reference_bundle_bytes is not None
    reference_key = "reference_bundle" if is_bundle else "extended_reference"
    reference_pin = shadow.get(reference_key) if isinstance(shadow, dict) else None
    if not isinstance(reference_pin, dict) or reference_pin.get(
        "sha256"
    ) != sha256_bytes(raw):
        raise ValueError("shadow profile overlay digest mismatch")
    return shadow, reference_key, request.shadow_profile_bytes


def _bind_acceptance_reference(
    request: IntegrationAcceptanceRequest,
    snapshot: IndexedSnapshot,
    spec: _ReferenceSpecification,
    receipt: dict[str, object],
) -> bytes | None:
    """Validate the exact reference and shadow pins before admitting the cohort."""
    reference_bytes = _acceptance_reference_bytes(request, spec)
    if reference_bytes is None:
        return None
    shadow, reference_key, shadow_bytes = _shadow_reference(
        request, spec, reference_bytes
    )
    reference = request.extended_reference
    if reference is None or reference.snapshot_id != snapshot.snapshot_id:
        raise ValueError("exact-scope reference belongs to a different snapshot")
    if request.reference_bundle_bytes is not None:
        _verify_executing_bundle(request, snapshot, spec, reference, shadow, receipt)
    elif shadow.get("reference_bundle") is not None:
        _require_snapshot_species_scope(reference, snapshot)
    if not _has_reviewed_overlay_outcome(spec.get("cases", [])):
        raise ValueError("exact-scope acceptance needs a reviewed extended outcome")
    receipt[reference_key + "_sha256"] = sha256_bytes(reference_bytes)
    receipt["shadow_profile_sha256"] = sha256_bytes(shadow_bytes)
    receipt["reference_cases_schema_version"] = 3
    return reference_bytes


def _check_bundle_capabilities(
    batch: BatchResult, spec: _ReferenceSpecification, checks: dict[str, str]
) -> None:
    try:
        _require_extended_capability_coverage(batch, spec)
    except ValueError:
        checks["method_specific_scope"] = "FAIL"
        raise


def _execute_acceptance(
    request: IntegrationAcceptanceRequest,
    snapshot: IndexedSnapshot,
    output_dir: Path,
    clock: Callable[[], float],
    receipt: dict[str, object],
    checks: dict[str, str],
) -> None:
    spec = _verified_labels(request)
    reference_bytes = _bind_acceptance_reference(request, snapshot, spec, receipt)
    is_bundle = request.reference_bundle_bytes is not None
    cohort = _admit_acceptance_cohort(request, snapshot, spec)
    if spec["schema_version"] in {2, 3}:
        _prepare_reference_scope(request, cohort, spec, receipt)
    if reference_bytes is not None:
        reference = request.extended_reference
        if reference is None:
            raise ValueError("exact-scope reference is missing")
        _require_reviewed_overlay_coverage(reference, spec)
    checks["stage0_admission"] = "PASS"
    receipt.update(
        stage0_manifest_sha256=cohort.manifest_sha256,
        reviewer_reference=spec["reviewer_reference"],
    )
    _write_execution_config(request, cohort, output_dir)
    batch, elapsed = _execute_cohort(request, snapshot, cohort.rows, clock)
    rendered = _verify_batch_outputs(
        request, snapshot, cohort.rows, batch, spec, checks
    )
    if reference_bytes is not None:
        _require_reviewed_cases_eligible(request, cohort, batch, spec)
    if is_bundle:
        _check_bundle_capabilities(batch, spec, checks)
    receipt.update(
        output_sha256={name: sha256_bytes(raw) for name, raw in rendered.items()},
        elapsed_seconds=elapsed,
        rows=len(cohort.rows),
        reference_cases_accepted=True,
    )
    for name, raw in rendered.items():
        (output_dir / name).write_bytes(raw)
    _record_pipeline_acceptance(request, receipt, cohort, batch)
    if spec["schema_version"] in {2, 3}:
        receipt["artifact_references"] = _publication_references(
            request, cohort, output_dir, rendered
        )
        validate_reference_coverage_receipt(receipt)
    checks["pipeline_integration"] = "PASS"
    if is_bundle:
        checks.update(
            coverage_exclusions="PASS",
            method_specific_scope="PASS",
            reference_semantic_schema="PASS",
            extended_reference="PASS",
        )
        receipt["capabilities"] = sorted(EXTENDED_POLICY_CAPABILITIES)
    receipt["status"] = "PASS"


def _has_identity_anchor(row: RowResult) -> bool:
    inputs = row.validated
    return any(
        (
            inputs.target_id,
            inputs.uniprot_accessions,
            inputs.auxiliary_uniprot_accessions,
            inputs.gene_id,
            inputs.gene_symbol,
            inputs.ensembl_gene_ids,
            inputs.entrez_gene_ids,
            inputs.approved_hgnc_symbols,
            inputs.raw_fields.get("hgnc"),
            inputs.raw_fields.get("ensembl_gene_id"),
            inputs.raw_fields.get("entrez_gene_id"),
        )
    )


def _has_reviewed_class(row: RowResult, expected: dict[str, object]) -> bool:
    return bool(
        isinstance(expected.get("effective_class"), str)
        and expected["effective_class"]
        and expected["effective_class"] == row.result.effective_class
        and expected.get("effective_source") == row.result.effective_source
        and row.result.effective_source == "local_rule"
        and any(
            item.evidence_id in row.result.local_evidence_ids
            and item.source_id == REVIEWED_CLASS_RULE
            for item in row.evidence.records
        )
    )


def _record_reviewed_methods(
    row: RowResult,
    expected: dict[str, object],
    methods: set[str],
    text_only_methods: set[str],
) -> None:
    if not (
        expected.get("match_status") == row.result.match_status == "matched"
        and expected.get("matched_target_id") == row.result.matched_target_id
        and row.result.matched_target_id
    ):
        return
    observed = set(row.match_methods)
    if len(observed) != 1:
        return
    methods.update(observed)
    if observed <= {EXACT_NAME, EXACT_SYNONYM, GENE_NAME} and not _has_identity_anchor(
        row
    ):
        text_only_methods.update(observed)


def _reviewed_executions(
    batch: BatchResult, spec: _ReferenceSpecification
) -> tuple[set[str], set[str], bool]:
    rows = {row.result.input_row_id: row for row in batch.rows}
    reviewed_ids = spec.get("scope_declaration", {}).get("reviewed_row_ids", [])
    if not isinstance(reviewed_ids, list) or any(
        not isinstance(row_id, str) for row_id in reviewed_ids
    ):
        raise ValueError("extended capabilities require reviewed row identities")
    reviewed = set(reviewed_ids)
    methods: set[str] = set()
    text_only_methods: set[str] = set()
    reviewed_class = False
    for case in spec.get("cases", []):
        row_id = case["input_row_id"]
        if case.get("reference_status") != "real_reference" or row_id not in reviewed:
            continue
        row = rows[row_id]
        expected = case["expected"]
        if expected.get("match_methods") != list(row.match_methods):
            continue
        _record_reviewed_methods(row, expected, methods, text_only_methods)
        if _has_reviewed_class(row, expected):
            reviewed_class = True
    return methods, text_only_methods, reviewed_class


def _require_extended_capability_coverage(
    batch: BatchResult, spec: _ReferenceSpecification
) -> None:
    """Qualify the full V33 capability set only from compared real cases.

    The caller has already verified the reviewed scope, case expectations,
    executed scenarios and evidence integrity. Unreviewed rows and merely
    present methods cannot establish these capabilities.
    """
    methods, text_only_methods, reviewed_class = _reviewed_executions(batch, spec)
    covered: set[str] = set()
    if {HGNC, ENSEMBL_GENE, ENTREZ_GENE} <= methods:
        covered.add("stable_gene_ids")
    if HGNC_NAME in methods:
        covered.add("approved_symbol")
    if {EXACT_NAME, EXACT_SYNONYM, GENE_NAME} <= text_only_methods:
        covered.add("text_only")
    if reviewed_class:
        covered.add("reviewed_class")
    missing = EXTENDED_POLICY_CAPABILITIES - covered
    if missing:
        raise ValueError(
            "extended capabilities lack reviewed execution: "
            + ", ".join(sorted(missing))
        )


def _has_reviewed_overlay_outcome(cases: object) -> bool:
    """Require a real case to check a complete nonempty overlay annotation."""
    if not isinstance(cases, list):
        return False
    for case in cases:
        if (
            not isinstance(case, dict)
            or case.get("reference_status") != "real_reference"
        ):
            continue
        expected: object = case.get("expected", {})
        if not isinstance(expected, dict):
            continue
        for fields in (
            ("iuphar_family_id", "iuphar_family_name"),
            ("iuphar_type_name", "iuphar_type_index"),
        ):
            values = (expected.get(fields[0]), expected.get(fields[1]))
            if all(isinstance(value, str) and value.strip() for value in values):
                return True
    return False


_OverlayProof = tuple[frozenset[str], frozenset[str]]
_OverlayOutcomes = dict[tuple[object, ...], list[_OverlayProof]]


def _overlay_decisions(expected: dict[str, object]) -> frozenset[str] | None:
    annotation_ids = expected.get("accepted_annotation_ids")
    if (
        not isinstance(annotation_ids, list)
        or not annotation_ids
        or any(not isinstance(item, str) or not item.strip() for item in annotation_ids)
        or len(set(annotation_ids)) != len(annotation_ids)
    ):
        return None
    return frozenset(annotation_ids)


def _case_overlay_proof(
    case: _ReferenceCase, reviewed: list[object]
) -> tuple[dict[str, object], _OverlayProof] | None:
    if (
        case.get("reference_status") != "real_reference"
        or case.get("input_row_id") not in reviewed
    ):
        return None
    expected = case.get("expected", {})
    if not isinstance(expected, dict) or expected.get("match_status") != "matched":
        return None
    decisions = _overlay_decisions(expected)
    if decisions is None:
        return None
    source_hashes = frozenset(
        item["sha256"] for item in case.get("source_references", [])
    )
    return expected, (source_hashes, decisions)


def _overlay_outcomes(
    spec: _ReferenceSpecification, reviewed: list[object]
) -> tuple[_OverlayOutcomes, _OverlayOutcomes]:
    family_outcomes: _OverlayOutcomes = {}
    type_outcomes: _OverlayOutcomes = {}
    for case in spec.get("cases", []):
        proof = _case_overlay_proof(case, reviewed)
        if proof is None:
            continue
        expected, evidence = proof
        for fields, outcomes in (
            (
                (
                    "matched_target_id",
                    "iuphar_family_id",
                    "iuphar_family_name",
                    "family_scope",
                ),
                family_outcomes,
            ),
            (
                (
                    "matched_target_id",
                    "iuphar_type_name",
                    "iuphar_type_index",
                    "type_scope",
                ),
                type_outcomes,
            ),
        ):
            values = tuple(expected.get(field) for field in fields)
            if all(isinstance(value, str) and value.strip() for value in values):
                outcomes.setdefault(values, []).append(evidence)
    return family_outcomes, type_outcomes


def _require_reviewed_family_names(
    reference: ExactScopeReference, family_outcomes: _OverlayOutcomes
) -> None:
    reviewed_family_names = {
        (key[1], key[2], source_hash, decision)
        for key, source_sets in family_outcomes.items()
        for source_hashes, decisions in source_sets
        for source_hash in source_hashes
        for decision in decisions
    }
    for name in reference.family_names:
        if (
            name.family_id,
            name.name,
            name.provenance.source_hash,
            name.provenance.decision_ref,
        ) not in reviewed_family_names:
            raise ValueError("unreviewed exact-scope family name in overlay")


def _provenance_in_proof(provenance: Provenance, proof: _OverlayProof) -> bool:
    hashes, decisions = proof
    return provenance.source_hash in hashes and provenance.decision_ref in decisions


def _membership_has_reviewed_outcome(
    membership: Membership, reference: ExactScopeReference, outcomes: _OverlayOutcomes
) -> bool:
    item_scope = f"{membership.taxon}:{membership.entity}"
    return any(
        _provenance_in_proof(membership.provenance, proof)
        and _provenance_in_proof(name.provenance, proof)
        for name in reference.family_names
        if name.family_id == membership.family_id
        for proof in outcomes.get(
            (membership.target_id, membership.family_id, name.name, item_scope), ()
        )
    )


def _type_has_reviewed_outcome(
    assertion: TypeAssertion, outcomes: _OverlayOutcomes
) -> bool:
    item_scope = f"{assertion.taxon}:{assertion.entity}"
    key = (assertion.target_id, assertion.type_name, assertion.type_index, item_scope)
    return any(
        _provenance_in_proof(assertion.provenance, proof)
        for proof in outcomes.get(key, ())
    )


def _require_reviewed_memberships(
    reference: ExactScopeReference, family_outcomes: _OverlayOutcomes
) -> None:
    for membership in reference.catalog.memberships:
        if (
            not membership.taxon
            or membership.component is not None
            or not _membership_has_reviewed_outcome(
                membership, reference, family_outcomes
            )
        ):
            raise ValueError("unreviewed exact-scope family membership in overlay")


def _require_reviewed_type_assertions(
    reference: ExactScopeReference, type_outcomes: _OverlayOutcomes
) -> None:
    for assertion in reference.catalog.type_assertions:
        if (
            not assertion.taxon
            or assertion.component is not None
            or not _type_has_reviewed_outcome(assertion, type_outcomes)
        ):
            raise ValueError("unreviewed exact-scope type assertion in overlay")


def _require_reviewed_overlay_coverage(
    reference: ExactScopeReference, spec: _ReferenceSpecification
) -> None:
    """Do not admit facts beyond the exact outcomes reviewed in this receipt."""
    scope = spec.get("scope_declaration", {})
    reviewed = scope.get("reviewed_row_ids", [])
    if not isinstance(reviewed, list):
        raise ValueError("exact-scope acceptance needs reviewed row identities")
    family_outcomes, type_outcomes = _overlay_outcomes(spec, reviewed)
    _require_reviewed_family_names(reference, family_outcomes)
    _require_reviewed_memberships(reference, family_outcomes)
    _require_reviewed_type_assertions(reference, type_outcomes)
    if not reference.catalog.memberships and not reference.catalog.type_assertions:
        raise ValueError("exact-scope acceptance needs reviewed overlay facts")


def _require_canonical_imports(spec: _ReferenceSpecification) -> None:
    """Allow only the explicit TaxID-preserving integration input profile."""
    imports = spec.get("source_imports", [])
    allowed = {BIOETL_TARGET_KERNEL_CSV_V1}
    if spec["schema_version"] in {2, 3}:
        allowed.add(BIOETL_TARGET_KERNEL_CSV_V2)
    if {item["source_path"] for item in imports} != set(
        spec["selected_source_paths"]
    ) or any(
        item["format_version"] not in allowed or item["target_kind"] != "protein"
        for item in imports
    ):
        raise ValueError(
            "integration acceptance requires explicit canonical TaxID input profiles"
        )


def _admit_acceptance_cohort(
    request: IntegrationAcceptanceRequest,
    snapshot: IndexedSnapshot,
    spec: _ReferenceSpecification,
) -> AdmittedCohort:
    """Bind complete Stage-0 rows and execution provenance to this snapshot."""
    _require_canonical_imports(spec)
    if request.provenance.snapshot_id != snapshot.snapshot_id:
        raise ValueError("execution provenance belongs to another snapshot")
    admitted = (
        snapshot.admission_complete
        if snapshot.admission_complete is not None
        else snapshot.complete
    )
    if not admitted:
        raise ValueError("complete admitted snapshot required")
    cohort = load_admitted_cohort(request.stage0_manifest, _volume_plan(spec))
    if not cohort.rows or len(cohort.rows) != spec["expected_rows"]:
        raise ValueError("full admitted cohort count differs from the frozen plan")
    return cohort


def _prepare_reference_scope(
    request: IntegrationAcceptanceRequest,
    cohort: AdmittedCohort,
    spec: _ReferenceSpecification,
    receipt: dict[str, object],
) -> None:
    if request.pipeline_report is None or request.pipeline_proof is None:
        raise ValueError(
            "V2 reference acceptance requires explicit pipeline proof and report paths"
        )
    receipt.update(
        validate_reference_specification(
            spec,
            cohort=cohort,
            provenance=request.provenance,
            root=request.expected_labels.parent,
        )
    )


def _write_execution_config(
    request: IntegrationAcceptanceRequest, cohort: AdmittedCohort, output_dir: Path
) -> None:
    """Preserve the exact run inputs before executing classification."""
    config = {
        "snapshot_manifest_sha256": request.snapshot_manifest_sha256,
        "expected_labels_sha256": request.expected_labels_sha256,
        "stage0_manifest_sha256": cohort.manifest_sha256,
        "run_id": request.run_id,
        "expected_rows": len(cohort.rows),
        "species_taxon_ids": (
            sorted(request.species_taxon_ids)
            if request.species_taxon_ids is not None
            else None
        ),
    }
    reference_bytes = (
        request.reference_bundle_bytes
        if request.reference_bundle_bytes is not None
        else request.extended_reference_bytes
    )
    if reference_bytes is not None:
        if not isinstance(request.shadow_profile_bytes, bytes):
            raise ValueError("exact-scope acceptance requires shadow profile bytes")
        reference_key = (
            "reference_bundle"
            if request.reference_bundle_bytes is not None
            else "extended_reference"
        )
        config[reference_key + "_sha256"] = sha256_bytes(reference_bytes)
        config["shadow_profile_sha256"] = sha256_bytes(request.shadow_profile_bytes)
        (output_dir / (reference_key.replace("_", "-") + ".json")).write_bytes(
            reference_bytes
        )
        if request.reference_bundle_bytes is not None:
            if not isinstance(request.bundle_review_bytes, bytes):
                raise ValueError("reference bundle requires reviewed-input bytes")
            (output_dir / "reference-review.json").write_bytes(
                request.bundle_review_bytes
            )
        (output_dir / "shadow-profile.json").write_bytes(request.shadow_profile_bytes)
    (output_dir / "execution-config.json").write_bytes(canonical_json_bytes(config))


def _execute_cohort(
    request: IntegrationAcceptanceRequest,
    snapshot: IndexedSnapshot,
    rows: tuple[RawTargetRow, ...],
    clock: Callable[[], float],
) -> tuple[BatchResult, float]:
    """Run the complete cohort within the existing approved volume bound."""
    start = clock()
    batch = classify_batch(
        rows,
        snapshot=snapshot,
        provenance=request.provenance,
        run_id=request.run_id,
        extended_reference=request.extended_reference,
        require_extended_reference=request.require_extended_reference
        or request.extended_reference is not None,
    )
    elapsed = clock() - start
    if batch.status != "processed" or not 0 <= elapsed <= VOLUME_TEST_SECONDS:
        raise AssertionError("full-cohort execution or approved volume limit failed")
    return batch, elapsed


def _verify_batch_outputs(
    request: IntegrationAcceptanceRequest,
    snapshot: IndexedSnapshot,
    rows: tuple[RawTargetRow, ...],
    batch: BatchResult,
    spec: _ReferenceSpecification,
    checks: dict[str, str],
) -> Mapping[str, bytes]:
    """Verify reviewed outcomes, evidence and frozen permutation determinism."""
    try:
        _check_cases(batch, spec, request.expected_labels.parent)
        if spec["schema_version"] in {2, 3}:
            validate_executed_reference_coverage(batch, spec)
    except AssertionError:
        checks["reference_cases"] = "FAIL"
        raise
    checks["reference_cases"] = "PASS"
    try:
        _check_evidence(batch, request.run_id)
    except AssertionError:
        checks["evidence_integrity"] = "FAIL"
        raise
    checks["evidence_integrity"] = "PASS"
    output_version = "3.3.0" if request.extended_reference is not None else "3.1.0"
    rendered = render_batch(
        batch,
        output_version=output_version,
        extended_reference=request.extended_reference,
    )
    repeated = classify_batch(
        tuple(reversed(rows)),
        snapshot=snapshot,
        provenance=request.provenance,
        run_id=request.run_id,
        extended_reference=request.extended_reference,
        require_extended_reference=request.require_extended_reference
        or request.extended_reference is not None,
    )
    if rendered != render_batch(
        repeated,
        output_version=output_version,
        extended_reference=request.extended_reference,
    ):
        checks["semantic_determinism"] = "FAIL"
        raise AssertionError("frozen-provenance permutation determinism failed")
    checks["semantic_determinism"] = "PASS"
    return rendered


def _binding_eligibility(
    row: RawTargetRow,
    result: ClassificationResult,
    semantic: dict[str, object],
    species_taxon_ids: frozenset[str] | None,
) -> tuple[Mapping[str, object], dict[str, object]]:
    raw_fields: Mapping[str, object] = dict(row.fields)
    business_json = row.fields.get("source_business_data")
    if not business_json:
        return raw_fields, semantic
    if species_taxon_ids is None:
        raise ValueError("canonical pipeline proof requires the profile species scope")
    business = json.loads(business_json)
    if not isinstance(business, dict):
        raise ValueError("canonical source business data must be an object")
    _, reason = target_input_eligibility(
        business, species_taxon_ids, policy=result.provenance.matching_policy_version
    )
    if reason is None:
        return raw_fields, semantic
    excluded = dict.fromkeys(semantic)
    excluded.update(status="not_applicable", reason=reason)
    return business, excluded


def _execution_bindings(
    cohort: AdmittedCohort,
    batch: BatchResult,
    species_taxon_ids: frozenset[str] | None = None,
    *,
    extended: bool = False,
) -> tuple[PipelineExecutionBinding, ...]:
    """Bind each admitted input to the semantic result of this execution."""
    by_row = {row.result.input_row_id: row for row in batch.rows}
    bindings: list[PipelineExecutionBinding] = []
    for row in cohort.rows:
        matched_row = by_row.get(row.input_row_id)
        if matched_row is None:
            raise ValueError("pipeline proof belongs to another admitted cohort")
        result = matched_row.result
        semantic = execution_semantics(result, extended=extended) | (
            {"match_method": list(matched_row.match_methods)} if extended else {}
        )
        raw_fields, semantic = _binding_eligibility(
            row, result, semantic, species_taxon_ids
        )
        bindings.append(
            PipelineExecutionBinding(
                row.input_row_id,
                raw_fields,
                semantic,
            )
        )
    return tuple(bindings)


def _require_reviewed_cases_eligible(
    request: IntegrationAcceptanceRequest,
    cohort: AdmittedCohort,
    batch: BatchResult,
    spec: _ReferenceSpecification,
) -> None:
    """Do not qualify a positive result excluded by the production pipeline."""
    positive = {
        case["input_row_id"]
        for case in spec["cases"]
        if case.get("reference_status") == "real_reference"
        and case.get("expected", {}).get("match_status") == "matched"
    }
    if any(
        row.input_row_id in positive and not row.fields.get("source_business_data")
        for row in cohort.rows
    ):
        raise ValueError("positive reference case lacks source business data")
    bindings = _execution_bindings(
        cohort, batch, request.species_taxon_ids, extended=True
    )
    ineligible = {
        item.input_row_id
        for item in bindings
        if item.semantic.get("status") == "not_applicable"
    }
    if positive & ineligible:
        raise ValueError("positive reference case was not eligible in the pipeline")


def _record_pipeline_acceptance(
    request: IntegrationAcceptanceRequest,
    receipt: dict[str, object],
    cohort: AdmittedCohort,
    batch: BatchResult,
) -> None:
    """Attach only a verified real pipeline occurrence to the receipt."""
    if request.pipeline_proof is None:
        raise ValueError("actual target pipeline integration proof is missing")
    expected_profile_sha256 = None
    if (
        request.extended_reference_bytes is not None
        or request.reference_bundle_bytes is not None
    ):
        if not isinstance(request.shadow_profile_bytes, bytes):
            raise ValueError("exact-scope pipeline proof requires shadow profile bytes")
        expected_profile_sha256 = sha256_bytes(request.shadow_profile_bytes)
    receipt["pipeline_proof_sha256"] = verify_pipeline_proof(
        request.pipeline_proof,
        request.snapshot_manifest_sha256,
        request.pipeline_report,
        provenance=request.provenance,
        expected_row_ids=tuple(row.input_row_id for row in cohort.rows),
        expected_execution=_execution_bindings(
            cohort,
            batch,
            request.species_taxon_ids,
            extended=request.extended_reference is not None,
        ),
        expected_profile_sha256=expected_profile_sha256,
    )
    if request.pipeline_report is not None:
        receipt["pipeline_report_sha256"] = sha256_file(request.pipeline_report)


def _publication_references(
    request: IntegrationAcceptanceRequest,
    cohort: AdmittedCohort,
    output_dir: Path,
    rendered: Mapping[str, bytes],
) -> list[dict[str, str]]:
    references = [
        _artifact_reference(
            "stage0_manifest", request.stage0_manifest, cohort.manifest_sha256
        ),
        _artifact_reference(
            "expected_labels", request.expected_labels, request.expected_labels_sha256
        ),
    ]
    reference_bytes = (
        request.reference_bundle_bytes
        if request.reference_bundle_bytes is not None
        else request.extended_reference_bytes
    )
    if reference_bytes is not None:
        if not isinstance(request.shadow_profile_bytes, bytes):
            raise ValueError("exact-scope acceptance requires shadow profile bytes")
        reference_key = (
            "reference_bundle"
            if request.reference_bundle_bytes is not None
            else "extended_reference"
        )
        references.append(
            _artifact_reference(
                reference_key,
                output_dir / (reference_key.replace("_", "-") + ".json"),
                sha256_bytes(reference_bytes),
            )
        )
        references.append(
            _artifact_reference(
                "shadow_profile",
                output_dir / "shadow-profile.json",
                sha256_bytes(request.shadow_profile_bytes),
            )
        )
        if request.reference_bundle_bytes is not None:
            if not isinstance(request.bundle_review_bytes, bytes):
                raise ValueError("reference bundle requires reviewed-input bytes")
            references.append(
                _artifact_reference(
                    "reference_reviewed_inputs",
                    output_dir / "reference-review.json",
                    sha256_bytes(request.bundle_review_bytes),
                )
            )
    for kind, path in (
        ("pipeline_proof", request.pipeline_proof),
        ("pipeline_report", request.pipeline_report),
    ):
        if path is not None:
            references.append(_artifact_reference(kind, path, sha256_file(path)))
    references.extend(_stage0_dependency_references(request.stage0_manifest))
    references.extend(
        _artifact_reference(name, output_dir / name, sha256_bytes(raw))
        for name, raw in rendered.items()
    )
    return references


def _artifact_reference(kind: str, path: Path, digest: str) -> dict[str, str]:
    if sha256_file(path) != digest:
        raise ValueError(
            "acceptance dependency bytes changed before receipt publication"
        )
    return {
        "kind": kind,
        "immutable_uri": path.resolve(strict=True).as_uri(),
        "sha256": digest,
    }


def _stage0_dependency_references(path: Path) -> list[dict[str, str]]:
    document = json.loads(path.read_bytes())
    references = []
    names = {
        "cohort_manifest.json": "cohort_manifest",
        "conversion_ledgers.json": "conversion_ledger",
    }
    for name, digest in document["artifact_sha256"].items():
        references.append(
            _artifact_reference(
                names.get(name, "stage0_proof:" + name), path.parent / name, digest
            )
        )
    for material in document["copies"]:
        references.append(
            _artifact_reference(
                "stage0_" + material["role"],
                path.parent / material["copy_path"],
                material["sha256"],
            )
        )
    return references
