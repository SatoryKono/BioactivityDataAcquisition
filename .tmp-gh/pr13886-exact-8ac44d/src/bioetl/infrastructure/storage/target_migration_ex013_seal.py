"""Pin the EX-013 self-qual seal generation for synthetic EX-014 rehearsal.

The seal is a bounded engineering artifact (scope ``ex013-self-qual-seed-v1``).
Binding it into a synthetic rehearsal receipt does not grant biological
admission or live V33 promotion.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from bioetl.infrastructure.adapters.iuphar import decode_json
from bioetl.infrastructure.storage.target_candidate_dependencies import (
    _reject_environment,
    _reject_links,
)
from iuphar_target_class.stage0.io import sha256_file

EX013_SEAL_PROFILE_SHA256 = (
    "17348b8e04cb2e6cb1561ed28fc1b7044210bda5c2cac1b11c632a02d631f662"
)
EX013_SEAL_ACCEPTANCE_SHA256 = (
    "a2d3784d1c0645a2a244ec7a87e4dd6af7284476d4419a2f2a3ad7e0d2c7edcc"
)
EX013_SEAL_META_SHA256 = (
    "a5f1db1ca7d69258093d9f98334ea37f3221e09e827d96364fbc12aafc6b6d23"
)
EX013_SEAL_SCOPE_ID = "ex013-self-qual-seed-v1"
EX013_SEAL_RELATIVE = (
    f"configs/reference/iuphar/extended-v1/seal-generations/{EX013_SEAL_PROFILE_SHA256}"
)


@dataclass(frozen=True, slots=True)
class Ex013SealBinding:
    """Workspace-relative pins for the archived EX-013 seal generation."""

    profile_path: str
    profile_sha256: str
    acceptance_path: str
    acceptance_sha256: str
    meta_path: str
    meta_sha256: str
    scope_id: str
    biological_accuracy_accepted: bool
    live_admitted: bool

    def document(self) -> dict[str, object]:
        return {
            "profile_path": self.profile_path,
            "profile_sha256": self.profile_sha256,
            "acceptance_path": self.acceptance_path,
            "acceptance_sha256": self.acceptance_sha256,
            "meta_path": self.meta_path,
            "meta_sha256": self.meta_sha256,
            "scope_id": self.scope_id,
            "biological_accuracy_accepted": self.biological_accuracy_accepted,
            "live_admitted": self.live_admitted,
            "qualification": "synthetic_not_admitted",
            "note": (
                "EX-013 self-qual seal bound for EX-014 synthetic rehearsal; "
                "biological admission and live cutover remain refused"
            ),
        }

    def binding_fields(self) -> dict[str, str]:
        """Flatten into string fields for TargetDeploymentBinding."""
        return {
            "sealed_profile_path": self.profile_path,
            "sealed_profile_sha256": self.profile_sha256,
            "sealed_acceptance_sha256": self.acceptance_sha256,
            "sealed_meta_sha256": self.meta_sha256,
            "sealed_scope_id": self.scope_id,
            "sealed_biological_accuracy_accepted": (
                "true" if self.biological_accuracy_accepted else "false"
            ),
            "sealed_live_admitted": "true" if self.live_admitted else "false",
        }


def _workspace_file(workspace: Path, relative: str) -> Path:
    part = Path(relative)
    if part.is_absolute() or not relative or ".." in part.parts:
        raise ValueError("EX-013 seal path must be a relative workspace path")
    path = workspace / part
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("EX-013 seal path must be an explicit absolute path")
    _reject_environment(path)
    _reject_links(path)
    resolved = path.resolve(strict=True)
    root = workspace.resolve(strict=True)
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError("EX-013 seal escapes the approved workspace")
    if not resolved.is_file():
        raise ValueError("EX-013 seal artifact is missing")
    return resolved


def load_ex013_seal_binding(workspace: Path) -> Ex013SealBinding:
    """Verify the archived EX-013 seal generation under the approved workspace."""
    root = workspace.resolve(strict=True)
    profile_relative = f"{EX013_SEAL_RELATIVE}/profile.json"
    acceptance_relative = f"{EX013_SEAL_RELATIVE}/acceptance.json"
    meta_relative = f"{EX013_SEAL_RELATIVE}/meta.json"
    profile = _workspace_file(root, profile_relative)
    acceptance = _workspace_file(root, acceptance_relative)
    meta = _workspace_file(root, meta_relative)
    profile_digest = sha256_file(profile)
    acceptance_digest = sha256_file(acceptance)
    meta_digest = sha256_file(meta)
    if profile_digest != EX013_SEAL_PROFILE_SHA256:
        raise ValueError("EX-013 seal profile digest mismatch")
    if acceptance_digest != EX013_SEAL_ACCEPTANCE_SHA256:
        raise ValueError("EX-013 seal acceptance digest mismatch")
    if meta_digest != EX013_SEAL_META_SHA256:
        raise ValueError("EX-013 seal meta digest mismatch")
    meta_document = decode_json(meta.read_bytes())
    if not isinstance(meta_document, dict):
        raise ValueError("EX-013 seal meta must be an object")
    if (
        meta_document.get("artifact") != "bioetl_iuphar_ex013_seal_generation"
        or meta_document.get("schema_version") != 1
        or meta_document.get("profile_sha256") != EX013_SEAL_PROFILE_SHA256
        or meta_document.get("acceptance_sha256") != EX013_SEAL_ACCEPTANCE_SHA256
    ):
        raise ValueError("EX-013 seal meta does not match the pinned generation")
    acceptance_document = decode_json(acceptance.read_bytes())
    if not isinstance(acceptance_document, dict):
        raise ValueError("EX-013 seal acceptance must be an object")
    scope = acceptance_document.get("scope_declaration")
    scope_id = scope.get("scope_id") if isinstance(scope, dict) else None
    if (
        acceptance_document.get("biological_accuracy_accepted") is not False
        or scope_id != EX013_SEAL_SCOPE_ID
    ):
        raise ValueError(
            f"EX-013 seal is not the bounded self-qual generation {EX013_SEAL_SCOPE_ID}"
        )
    return pinned_ex013_seal()


def pinned_ex013_seal() -> Ex013SealBinding:
    """Return the archived generation identity independently of its current availability."""
    return Ex013SealBinding(
        profile_path=f"{EX013_SEAL_RELATIVE}/profile.json",
        profile_sha256=EX013_SEAL_PROFILE_SHA256,
        acceptance_path=f"{EX013_SEAL_RELATIVE}/acceptance.json",
        acceptance_sha256=EX013_SEAL_ACCEPTANCE_SHA256,
        meta_path=f"{EX013_SEAL_RELATIVE}/meta.json",
        meta_sha256=EX013_SEAL_META_SHA256,
        scope_id=EX013_SEAL_SCOPE_ID,
        biological_accuracy_accepted=False,
        live_admitted=False,
    )


def verify_ex013_seal_binding(
    workspace: Path, binding_fields: dict[str, str]
) -> Ex013SealBinding:
    """Re-read the seal and compare against fields stored on a deployment binding."""
    seal = load_ex013_seal_binding(workspace)
    expected = seal.binding_fields()
    if any(binding_fields.get(key) != value for key, value in expected.items()):
        raise ValueError("deployment binding differs from the EX-013 seal pins")
    return seal


__all__ = [
    "EX013_SEAL_ACCEPTANCE_SHA256",
    "EX013_SEAL_META_SHA256",
    "EX013_SEAL_PROFILE_SHA256",
    "EX013_SEAL_RELATIVE",
    "EX013_SEAL_SCOPE_ID",
    "Ex013SealBinding",
    "load_ex013_seal_binding",
    "pinned_ex013_seal",
    "verify_ex013_seal_binding",
]
