"""Build a verifiable receipt for a restored synthetic V33 rehearsal."""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

import orjson
from deltalake import DeltaTable

from bioetl.infrastructure.storage.target_classification_migration import _lock
from bioetl.infrastructure.storage.target_classification_migration_bundle import (
    TargetMigrationPaths,
    _migration_resource_names,
    _tree_hashes,
)
from bioetl.infrastructure.storage.target_classification_migration_pins import (
    _public_pins,
    _source_pins,
)
from bioetl.infrastructure.storage.target_classification_migration_state import (
    TargetMigrationJournal,
)
from bioetl.infrastructure.storage.target_deployment_binding import (
    TargetDeploymentBinding,
    is_synthetic_rehearsal,
    migration_lock_root,
    sealed_profile_fields,
    validate_rehearsal_dependencies,
)
from bioetl.infrastructure.storage.target_migration_dependencies import (
    verify_target_dependencies,
)
from bioetl.infrastructure.storage.target_migration_ex013_seal import (
    verify_ex013_seal_binding,
)
from iuphar_target_class.stage0.io import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
)

_TABLES = ("silver", "gold", "composite_silver", "composite_gold")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _assert_journal_identity(state: TargetMigrationJournal) -> None:
    if (
        state.get("artifact") != "bioetl_target_migration"
        or state.get("schema_version") != 2
        or state.get("phase") != "rolled_back"
        or state.get("source_profile") not in {"V31", "V32"}
        or state.get("destination_profile") != "V33"
    ):
        raise ValueError(
            "receipt requires a completed four-table promotion and rollback"
        )


def _assert_journal_order(state: TargetMigrationJournal, order: list[str]) -> None:
    if (
        tuple(order[:-1]) != _TABLES
        or state.get("moved") != order
        or state.get("activated") != order
        or state.get("restored") != list(reversed(order))
    ):
        raise ValueError(
            "receipt requires a completed four-table promotion and rollback"
        )


def _assert_journal_binding(
    state: TargetMigrationJournal,
    binding: TargetDeploymentBinding,
    checked: dict[str, Path],
) -> None:
    if state.get("deployment_binding") != binding.document() or state.get(
        "paths"
    ) != {key: str(value) for key, value in checked.items()}:
        raise ValueError(
            "receipt requires a completed four-table promotion and rollback"
        )


def _assert_rolled_back_journal(
    state: TargetMigrationJournal,
    order: list[str],
    binding: TargetDeploymentBinding,
    checked: dict[str, Path],
) -> None:
    _assert_journal_identity(state)
    _assert_journal_order(state, order)
    _assert_journal_binding(state, binding, checked)


def _assert_restored_pins(
    checked: dict[str, Path], state: TargetMigrationJournal
) -> None:
    if _public_pins(_source_pins(checked)) != state["table_versions"]:
        raise ValueError("restored source Delta identities differ from the journal")
    if _tree_hashes(checked["assay"]) != state["assay_hashes"]:
        raise ValueError("restored assay bytes differ from the journal")


def _verified_state(
    paths: TargetMigrationPaths,
    checked: dict[str, Path],
    binding: TargetDeploymentBinding,
) -> TargetMigrationJournal:
    state = cast(
        "TargetMigrationJournal",
        orjson.loads((checked["backup"] / "journal.json").read_bytes()),
    )
    order = list(_migration_resource_names(checked))
    _assert_rolled_back_journal(state, order, binding, checked)
    validate_rehearsal_dependencies(
        checked,
        state["dependencies"] | state["dependency_backups"],
        workspace=paths.workspace,
        binding=binding.document(),
    )
    verify_target_dependencies(paths.workspace, state["dependencies"])
    verify_target_dependencies(paths.workspace, state["dependency_backups"])
    _assert_restored_pins(checked, state)
    return state


def _verify_restored_resources(
    checked: dict[str, Path], state: TargetMigrationJournal
) -> dict[str, dict[str, object]]:
    versions: dict[str, dict[str, object]] = {}
    for name in _migration_resource_names(checked):
        source = state["original_hashes"][name]
        candidate = state["candidate_hashes"][name]
        if (
            _tree_hashes(checked[name]) != source
            or _tree_hashes(checked["backup"] / f"copy-{name}") != source
            or _tree_hashes(checked["backup"] / f"failed-{name}") != candidate
        ):
            raise ValueError("receipt resource bytes do not match the restored journal")
        if name in _TABLES:
            before = state["table_versions"][name]
            version = before.get("version")
            if not isinstance(version, int) or isinstance(version, bool) or version < 0:
                raise ValueError("receipt source Delta version is invalid")
            table = DeltaTable(str(checked["backup"] / f"failed-{name}"))
            if (
                table.metadata().id != before["table_id"]
                or table.version() != version + 1
            ):
                raise ValueError("receipt candidate Delta identity or version differs")
            versions[name] = {
                "table_id": table.metadata().id,
                "source_version": version,
                "candidate_version": table.version(),
            }
    return versions


def _verify_evidence_digests(
    state: TargetMigrationJournal, composite: dict[str, object]
) -> None:
    pinned = (
        "frozen_sha256",
        "standalone_manifest_sha256",
        "composite_manifest_sha256",
    )
    for key in (*pinned, "oracle_sha256"):
        value = composite.get(key)
        if not isinstance(value, str) or not _SHA256.fullmatch(value):
            raise ValueError("receipt requires complete evidence digests")
        if key in pinned and value not in state["dependencies"].values():
            raise ValueError("receipt evidence is missing from the dependency closure")


def build_v33_rehearsal_receipt(
    paths: TargetMigrationPaths,
    *,
    deployment: TargetDeploymentBinding,
    code_sha256: str,
) -> dict[str, object]:
    """Read back rollback evidence; the caller must compute the supplied code digest.

    This mechanical receipt is not a production admission or a claim that the
    caller-supplied classification oracle is independent.
    """
    if not is_synthetic_rehearsal(deployment) or not _SHA256.fullmatch(code_sha256):
        raise ValueError("receipt requires a synthetic binding and a code SHA-256")
    checked = paths.checked(allow_composite=True)
    root = migration_lock_root(checked, workspace=paths.workspace, binding=deployment)
    with _lock(root):
        state = _verified_state(paths, checked, deployment)
        versions = _verify_restored_resources(checked, state)
        validation = state["validation"]
        composite = validation.get("composite")
        if (
            validation.get("qualification") != "synthetic_not_admitted"
            or validation.get("profile_sha256") != deployment.profile_sha256
            or validation.get("fk_closure") != "PASS"
            or not isinstance(composite, dict)
            or composite.get("candidate_profile_sha256") != deployment.profile_sha256
        ):
            raise ValueError("receipt requires the validated synthetic V33 profile")
        _verify_evidence_digests(state, composite)
        seal = verify_ex013_seal_binding(
            paths.workspace, sealed_profile_fields(deployment)
        )
        return {
            "artifact": "bioetl_target_v33_synthetic_rehearsal_receipt",
            "schema_version": 1,
            "status": "restored_bundle_verified",
            "qualification": "synthetic_not_admitted",
            "code_sha256": code_sha256,
            "profile_sha256": deployment.profile_sha256,
            "sealed_profile": seal.document(),
            "source_profile": state["source_profile"],
            "destination_profile": state["destination_profile"],
            "table_versions": versions,
            "journal_sha256": sha256_file(checked["backup"] / "journal.json"),
            "restored_resources_sha256": sha256_bytes(
                canonical_json_bytes(state["original_hashes"])
            ),
            "candidate_resources_sha256": sha256_bytes(
                canonical_json_bytes(state["candidate_hashes"])
            ),
            "dependency_closure_sha256": sha256_bytes(
                canonical_json_bytes(state["dependencies"])
            ),
            "frozen_sha256": composite.get("frozen_sha256"),
            "standalone_manifest_sha256": composite.get("standalone_manifest_sha256"),
            "composite_manifest_sha256": composite.get("composite_manifest_sha256"),
            "oracle_sha256": composite.get("oracle_sha256"),
            "limitations": [
                "synthetic data and profile; no production or biological admission",
                "EX-013 seal is bound for provenance only; biological_accuracy_accepted=false",
                "journal events are not independently attested by this receipt",
                "classification oracle independence is not established by this receipt",
                "reader maintenance visibility is not established by this receipt",
            ],
        }


def verify_v33_rehearsal_receipt(
    receipt: dict[str, object],
    paths: TargetMigrationPaths,
    *,
    deployment: TargetDeploymentBinding,
    code_sha256: str,
) -> None:
    """Re-read the journal and physical bundle, then compare the receipt."""
    expected = build_v33_rehearsal_receipt(
        paths, deployment=deployment, code_sha256=code_sha256
    )
    if canonical_json_bytes(receipt) != canonical_json_bytes(expected):
        raise ValueError("synthetic rehearsal receipt differs from physical evidence")


__all__ = ["build_v33_rehearsal_receipt", "verify_v33_rehearsal_receipt"]
