"""Validate the typed dependency closure of an experimental target candidate."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from bioetl.infrastructure.adapters.iuphar import decode_json
from bioetl.infrastructure.adapters.iuphar.snapshot_loader import OUTPUT_NAMES

_IUPHAR_TARGET_CSV = "_IUPHAR_target.csv"
_IUPHAR_FAMILY_CSV = "_IUPHAR_family.csv"
_IUPHAR_SOURCE_CSVS = frozenset({_IUPHAR_TARGET_CSV, _IUPHAR_FAMILY_CSV})
_SHA256_HEX = re.compile(r"[a-f0-9]{64}\Z")


def _digest(value: object) -> str:
    if not isinstance(value, str) or _SHA256_HEX.fullmatch(value) is None:
        raise ValueError("target dependency needs a lowercase SHA256")
    return value


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError("target dependency needs an object")
    return value


def _header(
    document: Mapping[str, object], artifact: str, versions: tuple[int, ...]
) -> None:
    if (
        document.get("artifact") != artifact
        or type(document.get("schema_version")) is not int
    ):
        raise ValueError("unsupported typed target dependency")
    if document["schema_version"] not in versions:
        raise ValueError("unsupported target dependency version")


class CandidateDependencyHandlers:
    """Candidate-specific handlers using the collector's verified references."""

    def reference(self, root: Path, value: object, kind: str | None = None) -> None:
        raise NotImplementedError

    def document(self, path: Path, kind: str, expected: str | None = None) -> None:
        raise NotImplementedError

    def add_candidate_profiles(
        self,
        profile: Path,
        profile_sha256: str,
        raw_profile: Path | None,
        raw_profile_sha256: str | None,
    ) -> None:
        """Collect one candidate and its optional pinned raw companion."""
        if (raw_profile is None) != (raw_profile_sha256 is None):
            raise ValueError(
                "raw candidate profile and digest must be supplied together"
            )
        self.document(profile, "candidate_profile", _digest(profile_sha256))
        if raw_profile is not None and raw_profile_sha256 is not None:
            self.document(
                raw_profile, "raw_candidate_profile", _digest(raw_profile_sha256)
            )

    def candidate_profile(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_extended_candidate_profile", (1, 2, 3))
        if document["schema_version"] in (2, 3):
            self.literal_candidate_profile(path, document)
            return
        if (
            set(document) != {"artifact", "schema_version", "snapshot", "acceptance"}
            or document["acceptance"] is not None
        ):
            raise ValueError("unsupported extended candidate profile")
        self.reference(path.parent, document["snapshot"], "candidate_snapshot")

    def literal_candidate_profile(
        self, path: Path, document: Mapping[str, object]
    ) -> None:
        """Preserve the fixed, source-bound EX-007 qualification closure."""
        from bioetl.infrastructure.adapters.iuphar import (
            validate_isolated_candidate_profile,
        )

        validate_isolated_candidate_profile(document)
        snapshot = _mapping(document.get("snapshot"))
        if (
            set(snapshot) != {"path", "sha256"}
            or snapshot.get("path") != "snapshot.json"
        ):
            raise ValueError("invalid extended candidate snapshot reference")
        self.reference(path.parent, snapshot)
        sources = _mapping(document.get("sources"))
        if set(sources) != _IUPHAR_SOURCE_CSVS:
            raise ValueError("invalid extended candidate source set")
        for name in sorted(_IUPHAR_SOURCE_CSVS):
            source = _mapping(sources[name])
            relative = f"2026.3.1/sources/reviewed/{name}"
            if (
                set(source) != {"path", "sha256"}
                or source.get("path") != f"../{relative}"
            ):
                raise ValueError("invalid extended candidate source path")
            self.reference(
                path.parent.parent, {"path": relative, "sha256": source["sha256"]}
            )

    def raw_candidate_profile(self, path: Path, document: Mapping[str, object]) -> None:
        """Collect the pinned raw candidate and its source without path traversal."""
        _header(document, "bioetl_iuphar_raw_species_candidate_profile", (1, 2))
        snapshot = _mapping(document.get("snapshot"))
        source = _mapping(document.get("source"))
        relative = "2026.3.1/sources/acquisition/raw/targets_and_families.csv"
        if (
            set(snapshot) != {"path", "sha256"}
            or snapshot.get("path") != "snapshot.json"
            or set(source) != {"path", "sha256"}
            or source.get("path") != f"../{relative}"
        ):
            raise ValueError("invalid raw candidate source references")
        self.reference(path.parent, snapshot)
        self.reference(
            path.parent.parent, {"path": relative, "sha256": source["sha256"]}
        )

    def candidate_snapshot(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_extended_snapshot_candidate", (1,))
        if (
            set(document)
            != {
                "artifact",
                "schema_version",
                "format",
                "base_snapshot",
                "reviewed_inputs",
                "admission_policy",
                "supplemental_csvs",
                "normalization_sha256",
            }
            or document["format"] != "gtopdb_extended_candidate_v1"
        ):
            raise ValueError("unsupported extended candidate snapshot")
        _digest(document["normalization_sha256"])
        self.reference(path.parent, document["base_snapshot"], "snapshot")
        self.reference(path.parent, document["reviewed_inputs"])
        self.reference(path.parent, document["admission_policy"])
        sources = _mapping(document["supplemental_csvs"])
        if set(sources) != _IUPHAR_SOURCE_CSVS:
            raise ValueError("unsupported extended candidate sources")
        for reference in sources.values():
            self.reference(path.parent, reference)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("target dependency needs a nonempty file reference")
    return value


def _safe_path(workspace: Path, path: Path) -> Path:
    candidate = (path if path.is_absolute() else workspace / path).absolute()
    if ".." in candidate.parts:
        raise ValueError("target dependency refuses parent traversal")
    _reject_links(candidate)
    _reject_environment(candidate)
    resolved = candidate.resolve()
    if resolved == workspace or not resolved.is_relative_to(workspace):
        raise ValueError("target dependency escapes the approved workspace")
    return resolved


def _workspace(path: Path) -> Path:
    _reject_links(path.absolute())
    return path.resolve(strict=True)


def _reject_links(path: Path) -> None:
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError("target dependency refuses symlink/junction paths")


def _reject_environment(path: Path) -> None:
    if any(
        part.lower().endswith(".env") or part.lower().startswith(".env.")
        for part in path.parts
    ):
        raise ValueError("environment files cannot enter target dependencies")


def _local_path(workspace: Path, value: str, *, base: Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        parsed = urlsplit(value)
        if parsed.scheme:
            if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
                raise ValueError(
                    "target dependency requires a resolvable local file URI"
                )
            if parsed.query or parsed.fragment or not parsed.path:
                raise ValueError("target dependency has an invalid file URI")
            path = Path(url2pathname(parsed.path))
            # Relative file URIs resolve from the receipt/document directory.
            if not path.is_absolute():
                path = base / path
        else:
            # Receipt immutable_uri values are stored relative to the receipt.
            path = base / path
    return _safe_path(workspace, path)


def _dependency_document(raw: bytes) -> Mapping[str, object]:
    try:
        return _mapping(decode_json(raw))
    except ValueError as exc:
        if str(exc) == "duplicate JSON key":
            raise ValueError("duplicate target dependency JSON key") from exc
        raise


class _DependencyCollector(CandidateDependencyHandlers):
    def __init__(
        self,
        workspace: Path,
        *,
        include_acceptance_proofs: bool = True,
        on_file: Callable[[str, bytes], None] | None = None,
    ) -> None:
        self.workspace = workspace
        self.include_acceptance_proofs = include_acceptance_proofs
        self.on_file = on_file
        self.dependencies: dict[str, str] = {}
        self.visited: set[tuple[Path, str, Path | None]] = set()
        # Matches snapshot_evidence._review: evidence paths are relative to the
        # coverage directory, not the nested review file directory.
        self._scope_evidence_root: Path | None = None

    def add(self, path: Path, expected: str | None = None) -> bytes:
        path = _safe_path(self.workspace, path)
        raw = path.read_bytes()
        digest = _sha256(raw)
        if expected is not None and digest != _digest(expected):
            raise ValueError("target dependency digest mismatch")
        key = path.relative_to(self.workspace).as_posix()
        previous = self.dependencies.get(key)
        if previous is not None and previous != digest:
            raise ValueError("target dependency changed during collection")
        self.dependencies[key] = digest
        if previous is None and self.on_file is not None:
            self.on_file(key, raw)
        return raw

    def document(self, path: Path, kind: str, expected: str | None = None) -> None:
        raw = self.add(path, expected)
        evidence_root = None
        if kind == "scope_review":
            evidence_root = self._scope_evidence_root or path.parent
        identity = (path, kind, evidence_root)
        if identity in self.visited:
            return
        self.visited.add(identity)
        document = _dependency_document(raw)
        handlers = {
            "profile": self.profile,
            "snapshot": self.snapshot,
            "reference_bundle": self.reference_bundle,
            "candidate_profile": self.candidate_profile,
            "candidate_snapshot": self.candidate_snapshot,
            "acquisition": self.acquisition,
            "coverage": self.coverage,
            "scope_review": self.scope_review,
            "acceptance": self.acceptance,
            "expected_labels": self.expected_labels,
            "pipeline_proof": self.proof,
            "stage0_manifest": self.stage0,
            "row_manifest": self.row,
            "fk_restoration": self.fk_restoration,
        }
        handlers[kind](path, document)

    def reference(self, root: Path, value: object, kind: str | None = None) -> None:
        reference = _mapping(value)
        relative = _text(reference.get("path"))
        if Path(relative).is_absolute() or urlsplit(relative).scheme:
            raise ValueError("typed target references require relative file paths")
        path = _local_path(self.workspace, relative, base=root)
        digest = _digest(reference.get("sha256"))
        if kind is None:
            self.add(path, digest)
        else:
            self.document(path, kind, digest)

    def profile(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_profile", (1, 2, 3))
        self.reference(path.parent, document.get("snapshot"), "snapshot")
        if document["schema_version"] == 3:
            self.reference(
                path.parent, document.get("reference_bundle"), "reference_bundle"
            )
        if document.get("acceptance") is not None:
            self.reference(path.parent, document["acceptance"], "acceptance")
        if document.get("reference_receipt") is not None:
            self.reference(path.parent, document["reference_receipt"])
        if document.get("extended_reference") is not None:
            # Exact-scope dictionary bytes must travel with replay archives.
            self.reference(path.parent, document["extended_reference"])

    def reference_bundle(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_exact_scope_reference", (1,))
        self.reference(path.parent, document.get("reviewed_inputs"))
        sources = _mapping(document.get("sources"))
        if set(sources) != _IUPHAR_SOURCE_CSVS:
            raise ValueError(
                "target reference bundle requires both supplemental sources"
            )
        for reference in sources.values():
            self.reference(path.parent, reference)

    def snapshot(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_snapshot", (1, 2))
        self.reference(path.parent, document.get("targets"))
        if document["schema_version"] == 2:
            self.reference(path.parent, document.get("projection_audit"))
            self.reference(path.parent, document.get("acquisition"), "acquisition")
            self.reference(path.parent, document.get("coverage"), "coverage")
            if "reviewed_inputs" in document:
                self.reference(path.parent, document["reviewed_inputs"])
                for reference in _mapping(
                    document.get("supplemental_csvs", {})
                ).values():
                    self.reference(path.parent, reference)

    def acquisition(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_acquisition", (1,))
        references = _mapping(document.get("raw_artifacts"))
        if not references:
            raise ValueError("target acquisition has no raw artifacts")
        for reference in references.values():
            self.reference(path.parent, reference)

    def coverage(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_coverage", (1,))
        previous = self._scope_evidence_root
        self._scope_evidence_root = path.parent
        try:
            self.reference(path.parent, document.get("review"), "scope_review")
        finally:
            self._scope_evidence_root = previous

    def scope_review(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_scope_review", (1,))
        references = document.get("evidence_references", [])
        if not isinstance(references, list):
            raise ValueError("scope review evidence references must be a typed list")
        evidence_root = self._scope_evidence_root or path.parent
        for reference in references:
            self.reference(evidence_root, reference)

    def acceptance(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_acceptance", (1, 2))
        # Historical shadow receipts bind hashes without a typed file closure.
        # Preserve their pinned bytes; load_profile still validates the receipt
        # and requires schema 2 whenever the configuration activates enrich.
        if document["schema_version"] == 1 or not self.include_acceptance_proofs:
            return
        references = document.get("artifact_references")
        if not isinstance(references, list) or not references:
            raise ValueError("target acceptance needs resolvable artifact references")
        for value in references:
            reference = _mapping(value)
            target = _local_path(
                self.workspace, _text(reference.get("immutable_uri")), base=path.parent
            )
            digest = _digest(reference.get("sha256"))
            kind = _acceptance_kind(reference.get("kind"))
            if kind in {"pipeline_proof", "stage0_manifest", "expected_labels"}:
                self.document(target, str(kind), digest)
            else:
                self.add(target, digest)

    def expected_labels(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_reference_cases", (1, 2, 3))
        cases = document.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError("expected labels need typed reviewed case proofs")
        for case in cases:
            self.review_proofs(path.parent, _mapping(case).get("source_references"))
        matrix = _mapping(document.get("reference_matrix", {}))
        for category in matrix.values():
            self.review_proofs(path.parent, _mapping(category).get("source_references"))

    def review_proofs(self, root: Path, references: object) -> None:
        if not isinstance(references, list) or not references:
            raise ValueError("reference review needs declared source proof files")
        for reference in references:
            self.reference(root, reference)

    def proof(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_iuphar_pipeline_evidence", (1,))
        self.artifacts(path.parent, document.get("artifact_sha256"), rows=True)
        if document.get("pipeline_report") is not None:
            self.reference(path.parent, document["pipeline_report"])

    def stage0(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "stage0_manifest", (1, 2))
        self.artifacts(path.parent, document.get("artifact_sha256"))

    def row(self, path: Path, document: Mapping[str, object]) -> None:
        if set(_mapping(document.get("artifact_sha256"))) != OUTPUT_NAMES:
            raise ValueError("target pipeline row needs all six artifact files")
        self.artifacts(path.parent, document.get("artifact_sha256"))

    def fk_restoration(self, path: Path, document: Mapping[str, object]) -> None:
        _header(document, "bioetl_target_fk_restoration", (1,))
        if document.get("status") != "validated_candidate":
            raise ValueError(
                "blocked target FK restoration cannot enter migration input"
            )
        sources = document.get("sources")
        files = document.get("candidate_files")
        if not isinstance(sources, list) or not sources:
            raise ValueError("target FK restoration needs source proofs")
        if not isinstance(files, list) or not files:
            raise ValueError("target FK restoration needs candidate bytes")
        for item in (*sources, *files):
            self.reference(self.workspace, item)

    def artifacts(self, root: Path, value: object, *, rows: bool = False) -> None:
        artifacts = _mapping(value)
        if not artifacts:
            raise ValueError("target proof has no artifact byte references")
        for name, digest in artifacts.items():
            kind = (
                "row_manifest"
                if rows and Path(name).name == "row-manifest.json"
                else None
            )
            self.reference(root, {"path": name, "sha256": digest}, kind)


def _acceptance_kind(value: object) -> str:
    kind = _text(value)
    known = {
        "stage0_manifest",
        "expected_labels",
        "cohort_manifest",
        "conversion_ledger",
        "pipeline_proof",
        "pipeline_report",
        "stage0_cohort",
        "stage0_evidence",
    }
    if kind not in known | OUTPUT_NAMES and not kind.startswith("stage0_proof:"):
        raise ValueError("unsupported acceptance artifact reference kind")
    return kind
