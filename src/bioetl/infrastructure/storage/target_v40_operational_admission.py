"""Bind an approved V40 release to actual profile and Delta writer identities."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from bioetl.domain.normalization.json import CanonicalJsonProfile, stable_json_hash
from bioetl.domain.normalization.target_candidate_policy import (
    CANDIDATE_SHA256,
    CandidatePolicy,
)
from bioetl.domain.normalization.target_classification_correction_contract import (
    CANDIDATE_RULES_VERSION,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_POLICY_SHA256,
)
from bioetl.infrastructure.config.config_root import resolve_configs_root
from bioetl.infrastructure.config.configs_root_env import read_bioetl_configs_root_env
from bioetl.infrastructure.storage.target_classification_table import open_target_table
from bioetl.infrastructure.storage.target_v40_operational_receipt import (
    V40DeploymentScope,
    V40OperationalAdmission,
    V40TablePin,
    _absolute_path,
    _sha256,
    _strict_json,
    load_v40_operational_receipt,
    read_v40_evidence_inputs,
    validate_v40_scope_paths,
)
from bioetl.infrastructure.storage.target_v40_qualification import (
    assert_v40_qualification_recovery_paths,
)

if TYPE_CHECKING:
    from bioetl.infrastructure.adapters.iuphar.evidence_store import (
        LocalTargetClassificationEvidenceStore,
    )
    from bioetl.infrastructure.adapters.iuphar.snapshot_models import (
        LoadedIupharProfile,
    )


def _validate_policy(scope: V40DeploymentScope, root: Path) -> None:
    pins = scope.pins
    policy = CandidatePolicy(
        _absolute_path(root / "candidate-v4/admission-v1.json").read_bytes()
    )
    if (
        pins.candidate_admission_sha256 != CANDIDATE_SHA256
        or pins.family_catalog_sha256 != EFFECTIVE_SUBCLASS_V4_POLICY_SHA256
        or pins.correction_rules != CANDIDATE_RULES_VERSION
        or pins.profile_sha256 != policy.profile_sha256
        or pins.acceptance_sha256 != policy.acceptance_sha256
        or pins.snapshot_manifest_sha256 != policy.snapshot_sha256
    ):
        raise ValueError("V40 operational admission differs from the candidate policy")
    config = Path(scope.config_root)
    profile_manifest = _absolute_path(scope.profile_manifest)
    if (
        not profile_manifest.is_relative_to(config)
        or _sha256(profile_manifest.read_bytes()) != pins.profile_sha256
    ):
        raise ValueError("V40 profile bytes differ from the approved release")
    target = _absolute_path(config / "entities/chembl/target.yaml").read_bytes()
    composite = _absolute_path(config / "composites/target.yaml").read_bytes()
    if (_sha256(target), _sha256(composite)) != (
        scope.standalone_config_sha256,
        scope.composite_config_sha256,
    ):
        raise ValueError("V40 writer configurations differ from the approved release")
    selected = yaml.safe_load(target)["pipeline"]["target_classification"]
    manifest = _absolute_path(config.parent / selected["snapshot_manifest"])
    if (
        selected["mode"],
        selected["table_contract"],
        selected["snapshot_manifest_sha256"],
        manifest,
        yaml.safe_load(composite)["composite"]["gold_contract_version"],
    ) != ("enrich", "4.0.0", pins.profile_sha256, profile_manifest, "2.0.0"):
        raise ValueError("V40 active configurations select a different profile")


def _baseline_matches(
    scope: V40DeploymentScope, data: object, *, exact_paths: bool
) -> None:
    """Bind native fresh-root qualification/rollback evidence to the actual four tables."""
    if (
        not isinstance(data, dict)
        or data.get("artifact") != "bioetl_target_v40_fresh_root_rehearsal_v1"
    ):
        raise ValueError("V40 native qualification baseline is missing")
    if (
        data.get("standalone_contract"),
        data.get("composite_gold_contract"),
        data.get("profile_sha256"),
        data.get("qualification_admission_sha256"),
    ) != ("4.0.0", "2.0.0", scope.pins.profile_sha256, CANDIDATE_SHA256):
        raise ValueError("V40 qualification baseline source pins differ")
    pins = scope.pins
    release_pins = {
        "profile_sha256": pins.profile_sha256,
        "acceptance_sha256": pins.acceptance_sha256,
        "snapshot_manifest_sha256": pins.snapshot_manifest_sha256,
        "rules_version": pins.rules_version,
        "matching_policy_version": pins.matching_policy_version,
        "classification_schema_version": pins.classification_schema_version,
        "normalization_version": pins.normalization_version,
        "gold_family_approvals_sha256": pins.reference_pins.get(
            "gold_family_approvals"
        ),
        "table_contract": pins.table_contract,
        "composite_contract": pins.composite_contract,
    }
    if None in release_pins.values() or data.get("release_pins") != release_pins:
        raise ValueError("V40 qualification baseline release pins differ")
    if exact_paths and (
        data.get("config_root"),
        data.get("data_root"),
        data.get("release_id"),
    ) != (
        scope.config_root,
        scope.data_root,
        scope.release_id,
    ):
        raise ValueError("V40 qualification baseline roots differ")
    tables = data.get("tables")
    if (
        not isinstance(tables, list)
        or len(tables) != 4
        or not all(isinstance(table, dict) for table in tables)
    ):
        raise ValueError("V40 qualification baseline requires four tables")
    identity = {(table["owner"], table["layer"]): table for table in tables}
    for pin in scope.tables:
        actual = identity.get((pin.owner, pin.layer), {})
        expected = pin.model_dump()
        if not exact_paths:
            expected.pop("path")
        if (
            actual.get("exists") is not True
            or type(actual.get("delta_version")) is not int
            or type(actual.get("row_count")) is not int
            or any(actual.get(key) != value for key, value in expected.items())
        ):
            raise ValueError("V40 qualification/rollback table identity differs")


def _validate_native_evidence(
    kind: str, scope: V40DeploymentScope, inputs: list[bytes]
) -> None:
    data = _strict_json(inputs[0])
    if kind == "qualification":
        _baseline_matches(scope, data, exact_paths=True)
    elif kind == "rollback":
        journal = data
        if (
            not isinstance(journal, dict)
            or journal.get("production_cutover") is not False
            or (
                journal.get("artifact"),
                journal.get("phase"),
                journal.get("production_cutover"),
            )
            != ("bioetl_target_v40_fresh_root_rehearsal_v1", "rolled_back", False)
        ):
            raise ValueError(
                "V40 rollback requires the completed qualification-only journal"
            )
        _baseline_matches(scope, journal.get("candidate_baseline"), exact_paths=False)
        legacy = journal.get("legacy_baseline")
        if (
            not isinstance(legacy, dict)
            or len(inputs) < 2
            or (
                legacy.get("standalone_contract"),
                legacy.get("composite_gold_contract"),
            )
            != ("3.7.0", "1.7.0")
        ):
            raise ValueError("V40 rollback baseline or active readback is missing")
        binding = _strict_json(inputs[1])
        if (
            not isinstance(binding, dict)
            or binding.get("production_cutover") is not False
            or (
                binding.get("artifact"),
                binding.get("production_cutover"),
                binding.get("config_root"),
                binding.get("data_root"),
            )
            != (
                journal["artifact"],
                False,
                legacy.get("config_root"),
                legacy.get("data_root"),
            )
        ):
            raise ValueError(
                "V40 rollback active binding does not select its legacy baseline"
            )
        tables = legacy.get("tables")
        if not isinstance(tables, list) or len(tables) != 4:
            raise ValueError("V40 rollback legacy baseline is incomplete")
        before = {
            (table["owner"], table["layer"]): (
                table.get("row_count"),
                table.get("key_set_sha256"),
            )
            for table in tables
            if isinstance(table, dict)
        }
        if before != {
            (pin.owner, pin.layer): (pin.row_count, pin.key_set_sha256)
            for pin in scope.tables
        }:
            raise ValueError("V40 rollback legacy table cohorts differ")
    elif kind == "preliminary_ci" and (
        not isinstance(data, dict)
        or data.get("headSha") != scope.candidate_revision
        or data.get("conclusion") != "success"
        or data.get("status") != "completed"
    ):
        raise ValueError("V40 preliminary CI does not attest the exact candidate head")


def load_v40_operational_admission(path: Path) -> V40OperationalAdmission:
    """Reload authority and independently recheck the actual configuration bytes."""
    receipt = load_v40_operational_receipt(path)
    try:
        _validate_policy(receipt.scope, path.parent)
        for kind in ("qualification", "rollback", "preliminary_ci"):
            _validate_native_evidence(
                kind, receipt.scope, read_v40_evidence_inputs(receipt, kind)
            )
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        raise ValueError(
            f"V40 operational release evidence cannot be verified: {exc}"
        ) from exc
    return receipt


def validate_v40_operational_profile(
    receipt: V40OperationalAdmission, profile: LoadedIupharProfile
) -> None:
    """Check the actual loaded scientific profile against the approved release."""
    pins = receipt.scope.pins
    if (
        profile.profile_sha256 != pins.profile_sha256
        or profile.profile_uri != Path(receipt.scope.profile_manifest).as_uri()
        or profile.acceptance_sha256 != pins.acceptance_sha256
        or profile.snapshot.snapshot_manifest_sha256 != pins.snapshot_manifest_sha256
        or dict(profile.reference_pins) != pins.reference_pins
        or profile.rules_version != pins.rules_version
        or profile.matching_policy_version != pins.matching_policy_version
        or profile.classification_schema_version != pins.classification_schema_version
        or profile.normalization_version != pins.normalization_version
    ):
        raise ValueError("V40 operational admission does not match the loaded profile")


def _verify_table(table_pin: V40TablePin, *, activation: bool) -> None:
    from deltalake import DeltaTable
    from deltalake.exceptions import DeltaError

    from bioetl.infrastructure.storage.target_classification_migration_bundle import (
        _tree_hashes,
    )

    path = _absolute_path(table_pin.path)
    opened = open_target_table(path)
    if opened is None:
        raise ValueError(
            "V40 operational admission requires the complete existing table set"
        )
    opened.validate_v40_projection()
    try:
        table = DeltaTable(str(path))
        version = table.version()
        if version < table_pin.delta_version or (
            activation and version != table_pin.delta_version
        ):
            raise ValueError("V40 table version differs from its activation version")
        if (
            str(table.metadata().id) != table_pin.delta_table_id
            or _sha256(table.schema().to_json().encode())
            != table_pin.delta_schema_sha256
        ):
            raise ValueError(
                "V40 current table identity or schema differs from its activation baseline"
            )
        _verify_activation_snapshot(table, table_pin, path)
        if activation or version == table_pin.delta_version:
            content = stable_json_hash(
                _tree_hashes(path), profile=CanonicalJsonProfile.DOMAIN_STDLIB_V1
            )
            if content != table_pin.content_sha256:
                raise ValueError(
                    "V40 initial table files differ from the qualified baseline"
                )
    except DeltaError as exc:
        raise ValueError("V40 activation history cannot be verified") from exc


def validate_v40_activation_tables(scope: V40DeploymentScope) -> None:
    """Check exact initial versions before an external deployment activates writers."""
    validate_v40_scope_paths(scope)
    for table in scope.tables:
        _verify_table(table, activation=True)


def _verify_activation_snapshot(table: object, pin: V40TablePin, path: Path) -> None:
    from deltalake import DeltaTable

    from bioetl.infrastructure.storage.target_v37_fresh_root_pins import key_set_digest

    if not isinstance(table, DeltaTable):
        raise ValueError("V40 requires a Delta table")
    if table.version() == pin.delta_version:
        snapshot = table
    else:
        versions = [entry.get("version") for entry in table.history()]
        retained = [version for version in versions if type(version) is int]
        if not retained:
            raise ValueError("V40 table history is unavailable")
        if pin.delta_version < min(retained):
            return  # The activation commit has been removed by ordinary log retention.
        snapshot = DeltaTable(str(path), version=pin.delta_version)
    if (
        str(snapshot.metadata().id) != pin.delta_table_id
        or _sha256(snapshot.schema().to_json().encode()) != pin.delta_schema_sha256
    ):
        raise ValueError("V40 retained activation snapshot identity or schema differs")
    ids = (
        snapshot.to_pyarrow_table(columns=["target_id"]).column("target_id").to_pylist()
    )
    if (
        len(ids) != pin.row_count
        or len(set(ids)) != pin.row_count
        or key_set_digest(snapshot) != pin.key_set_sha256
    ):
        raise ValueError("V40 retained activation snapshot cohort differs")


def assert_v40_operational_pair(
    paths: tuple[Path, Path], *, composite: bool
) -> V40OperationalAdmission:
    """Recheck actual paths and all four identities before a normal writer/recovery."""
    env_root = read_bioetl_configs_root_env()
    if env_root:
        _absolute_path(env_root)
    root = resolve_configs_root()
    receipt = load_v40_operational_admission(
        root / "reference/iuphar/operational-admission.json"
    )
    owner = "composite" if composite else "chembl"
    expected = tuple(
        Path(
            next(
                table.path
                for table in receipt.scope.tables
                if table.owner == owner and table.layer == layer
            )
        )
        for layer in ("silver", "gold")
    )
    if tuple(_absolute_path(path) for path in paths) != expected:
        raise ValueError(
            "V40 operational writer destinations differ from the bound pair"
        )
    for table in receipt.scope.tables:
        _verify_table(table, activation=False)
    return receipt


def validate_v40_recovery_scope(
    admission: V40OperationalAdmission | None,
    evidence_store: LocalTargetClassificationEvidenceStore,
    profile: LoadedIupharProfile | None,
    evidence_root: Path | None,
    recovery_root: Path,
) -> int | None:
    """Bind recovery evidence, journal location and minimum restore version."""
    if profile is None or evidence_root is None:
        raise ValueError(
            "V40 recovery requires an exact loaded profile and evidence root"
        )
    evidence_root = _absolute_path(evidence_root)
    recovery_root = _absolute_path(recovery_root)
    if evidence_store._root != evidence_root or evidence_store._pins() != {
        "mode": "enrich",
        "profile_sha256": profile.profile_sha256,
        "snapshot_manifest_sha256": profile.snapshot.snapshot_manifest_sha256,
        "normalization_version": profile.normalization_version,
        "rules_version": profile.rules_version,
        "classification_schema_version": profile.classification_schema_version,
        "matching_policy_version": profile.matching_policy_version,
    }:
        raise ValueError(
            "V40 recovery store does not bind the exact evidence root and profile"
        )
    if admission is None:
        from bioetl.infrastructure.config.target_candidate_admission import (
            validate_qualification_admission,
        )

        assert_v40_qualification_recovery_paths(evidence_root, recovery_root)
        validate_qualification_admission(
            profile,
            root=resolve_configs_root() / "reference/iuphar",
            table_contract="4.0.0",
            composite=True,
            composite_contract="2.0.0",
        )
        return None
    validate_v40_operational_profile(admission, profile)
    control = Path(admission.scope.data_root) / "output/control"
    if (
        evidence_root != control / "target_classification"
        or not recovery_root.is_relative_to(control)
        or recovery_root == control
        or recovery_root.is_relative_to(evidence_root)
        or evidence_root.is_relative_to(recovery_root)
    ):
        raise ValueError(
            "V40 recovery journal and evidence must stay in their admitted control scope"
        )
    return next(
        pin.delta_version
        for pin in admission.scope.tables
        if pin.owner == "composite" and pin.layer == "silver"
    )
