"""Bind an approved V40 release to actual profile and Delta writer identities."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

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
from bioetl.infrastructure.adapters.iuphar.snapshot_models import LoadedIupharProfile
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


def _validate_native_evidence(
    kind: str, scope: V40DeploymentScope, inputs: list[bytes]
) -> None:
    from bioetl.infrastructure.storage.target_v37_fresh_root_pins import (
        verify_v40_qualification_baseline,
        verify_v40_rollback_readback,
    )

    data = _strict_json(inputs[0])
    if kind == "qualification":
        verify_v40_qualification_baseline(scope, data, exact_paths=True)
    elif kind == "rollback":
        if len(inputs) < 2:
            raise ValueError("V40 rollback active readback is missing")
        verify_v40_rollback_readback(scope, data, _strict_json(inputs[1]))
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


def validate_v40_operational_writer(
    path: Path,
    profile: LoadedIupharProfile,
    *,
    destinations: tuple[str, str],
    composite: bool,
    composite_contract: str | None,
) -> None:
    """Bind the logical writer route and loaded profile to operational admission."""
    expected = (
        ("composite/target", "composite/target")
        if composite
        else ("chembl.target", "chembl.target")
    )
    if destinations != expected or (composite and composite_contract != "2.0.0"):
        raise ValueError(
            "V40 operational admission differs from the target writer contract or table names"
        )
    receipt = load_v40_operational_admission(path)
    validate_v40_operational_profile(receipt, profile)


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
    store_root: Path,
    store_pins: Mapping[str, object],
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
    if store_root != evidence_root or store_pins != {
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
