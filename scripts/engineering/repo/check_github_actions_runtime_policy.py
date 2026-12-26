#!/usr/bin/env python3
"""Validate GitHub Actions references against runtime policy allowlist."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_DOCKER_SCHEME = "docker://"
ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS_DIR = ROOT / ".github/workflows"
COMPOSITE_ACTIONS_DIR = ROOT / ".github/actions"
REMOTE_ARTIFACTS_FILE = ROOT / "configs/quality/github_actions_remote_artifacts.yaml"
# Local composite-action checkouts may vendor node_modules; rglob of those
# trees times out architecture-fast on Windows.
_COMPOSITE_ACTION_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        ".venv-win",
        "__pycache__",
        "dist",
        "node_modules",
        "vendor",
    }
)

ALLOWED_USES: dict[str, set[str]] = {
    "SatoryKono/BioactivityDataAcquisition/.github/actions/setup-python-uv": {
        "d86bb7b8a4e8407c8bc35392cb52192137d649ca",  # main
        "4d46594b319b39d24f0bb239b699362d7f4288bb",  # PR #12425
        "e890a12b5232f1feb50722de6433c7391bc30a7d",  # PR #12425
    },
    "SatoryKono/BioactivityDataAcquisition/.github/workflows/docker.yml": {
        "89fbcab7461c6400f8b2df38ebd95375713e7d32",  # #12417
        "84548f8bfed680b9415fc6855d6be059ffd9d1ab",  # Docker workflow pin
        "cfc518a21c94eba702157209946b38cd21a9ce7a",  # trusted main Docker lane
        "fb73a60a64bd0a914b6e84dd6d0fafd7ea1b146c",  # trusted main Docker lane
        "91dc23bb4f904a028a1ce4c7e1c101b4a8dacddf",  # trusted main Docker lane
        "390e7fd01eea914f934ffb7dc9aeaab5d1d54a80",  # #13165 validation-only workflow
        "8594db000e1ceaf1727d7cfe0fda0b02d6865b38",  # trusted main Docker lane
    },
    "SatoryKono/BioactivityDataAcquisition/.github/workflows/docs.yml": {
        "f377cff40abf52d63220346b9ab64814f3081ca6",  # #12374 docs concurrency
        "0deeafe064844e467b6c5943430dbfb3b80333ba",  # #12565 docs concurrency
        "02888d30cd4e343eeb9778fb8bbea8098591cf3d",  # docs lane base SHA
        "f6f924bd6d3cf362e14a20206bd611179ca800a3",  # trusted main docs lane
        "cfc518a21c94eba702157209946b38cd21a9ce7a",  # trusted main docs lane
        "fb73a60a64bd0a914b6e84dd6d0fafd7ea1b146c",  # trusted main docs lane
        "6a26fa1d9b6b7d6da5fed72c24d98c593f6636c8",  # trusted main docs SVG drift
        "6b0bfeba7d9a50c503539ddc637a60f3a33fe02f",  # trusted main Mermaid syntax scope
        "d7a408e10ffb71351c5cc65c84fdfe2089d620c8",  # trusted main Mermaid CLI compatibility
        "096b4063de05669cc51d6dbc286b0e35c3502e1f",  # trusted main SVG-only diagram drift
        "8594db000e1ceaf1727d7cfe0fda0b02d6865b38",  # trusted main docs lane
        "179f5e92887b48ce5819d0630c196736b46072b9",  # #14931 parallel docs checks
        "972418b248a3c1196d33c693275eab2aa410b170",  # #15016 parallel Mermaid validation
        "91dc23bb4f904a028a1ce4c7e1c101b4a8dacddf",  # trusted main docs lane
    },
    "actions/attest-build-provenance": {
        "977bb373ede98d70efdf65b84cb5f73e068dcc2a",  # v3
        "4d101475d8b20a2381f78447822ac1eab6504dd8",  # v4.2.2
    },
    "actions/checkout": {
        "de0fac2e4500dabe0009e67214ff5f5447ce83dd",  # v6.0.2
        "3d3c42e5aac5ba805825da76410c181273ba90b1",  # v7.0.1
    },
    "actions/setup-python": {
        "a309ff8b426b58ec0e2a45f0f869d46889d02405",  # v6.2.0
        "5fda3b95a4ea91299a34e894583c3862153e4b97",  # v7.0.0
        "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",  # v7.1.0
    },
    "actions/cache": {
        "27d5ce7f107fe9357f9df03efb73ab90386fccae",  # v5.0.5
        "55cc8345863c7cc4c66a329aec7e433d2d1c52a9",  # v6.1.0
    },
    "actions/cache/restore": {
        "27d5ce7f107fe9357f9df03efb73ab90386fccae",  # v5.0.5
        "55cc8345863c7cc4c66a329aec7e433d2d1c52a9",  # v6.1.0
    },
    "actions/cache/save": {
        "27d5ce7f107fe9357f9df03efb73ab90386fccae",  # v5.0.5
        "55cc8345863c7cc4c66a329aec7e433d2d1c52a9",  # v6.1.0
    },
    "actions/upload-artifact": {
        "043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",  # v7.0.1
        "cf430e030ddbb5b0abf93d22962f4752f3646cd9",  # v7.0.2
    },
    "actions/setup-node": {
        "48b55a011bda9f5d6aeb4c2d9c7362e8dae4041e",  # v6.4.0
        "249970729cb0ef3589644e2896645e5dc5ba9c38",  # v6.5.0
    },
    "actions/download-artifact": {
        "3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c",  # v8.0.1
        "9000827ccba6bdab643e8b6fd33ac0654aef8333",  # v8.0.2
    },
    "actions/github-script": {
        "f28e40c7f34bde8b3046d885e986cb6290c5673b",  # v7
        "ed597411d8f924073f98dfc5c65a23a2325f34cd",  # v8.0.0
    },
    "actions/labeler": {
        "8558fd74291d67161a8a78ce36a881fa63b766a9",  # v5
        "bf12e9b00b37c5c0ca2b87b79b2daf7891dbda13",  # v7.0.0
    },
    "actions/stale": {
        "5bef64f19d7facfb25b37b414482c7164d639639",  # v9
        "1e223db275d687790206a7acac4d1a11bd6fe629",  # v10.4.0
    },
    "actions/dependency-review-action": {
        "a1d282b36b6f3519aa1f3fc636f609c47dddb294",  # v5.0.0
        "bbc44d14a204704ccc493733616cd1e93a0321ec",  # v5.0.1
    },
    "astral-sh/setup-uv": {
        "37802adc94f370d6bfd71619e3f0bf239e1f3b78",  # v7 (canonical; composite setup-python-uv)
        "20cfd1bf945f4377ade1205e4dbc17946fc9a30d",  # v10.0.1
        "bec219d24cd3e171d82865faccec33120bb574f4",  # v10.1.0
        "18d369b23da25a81e9458561248e1aafff6a70fa",  # v10.3.1
        "68559e99cc807c1eb7e9238fd43a15bba460eec2",  # v10.3.3
        "1db35dd8eee11c5894872e0b383ae6c406cf738d",  # v10.4.0
        "36300bab3f61b84e19f32b6bd26b7897f3c7e951",  # v10.4.2
    },
    "SonarSource/sonarqube-scan-action": {
        "fd88b7d7ccbaefd23d8f36f73b59db7a3d246602",
    },
    "anchore/sbom-action": {
        "e22c389904149dbc22b58101806040fa8d37a610",  # v0.24.0
        "66cbf4bc1f1c0d2edc94016e65bc221b6bb0ad6c",  # v0.24.3
        "dfcb83b97731532d72be422cbc51ee64adb6fd56",  # v0.24.4
    },
    "aquasecurity/trivy-action": {
        "57a97c7e7821a5776cebc9bb87c984fa69cba8f1",  # v0.35.0
        "ed142fd0673e97e23eac54620cfb913e5ce36c25",  # v0.36.0
    },
    "docker/build-push-action": {
        "ca052bb54ab0790a636c9b5f226502c73d547a25",  # v5.4.0
        "c3c9e263c25d99ce0380d002d59b67737d91b0dc",  # v7.4.0
    },
    "docker/login-action": {
        "dbcb813823bdd20940b903addbd779551569679f",  # v4.6.0
        "81c6f93d4bc991e510b342a00b419b3bb4efc5c6",  # v4.7.0
        "8aa5831fb8d48d8f76594c7ddde61ae58019f550",  # v4.8.0
    },
    "docker/setup-buildx-action": {
        "bb05f3f5519dd87d3ba754cc423b652a5edd6d2c",  # v4.2.0
        "f87e5991a6d7451dcb8d9637bfbc97413f497069",  # v4.4.1
    },
    "gitleaks/gitleaks-action": {
        "e0c47f4f8be36e29cdc102c57e68cb5cbf0e8d1e",  # v3.0.0
    },
    "github/codeql-action/init": {
        "db488ddef3bf6cb639b32c2e9a7c0a7ea8271d28",  # v4.37.8
        "cdf488f595d80d6e07e03d4674febd5ab45fa938",  # v4.37.9
        "b96794f015dfd88f77b49b1c93e0fa7110f94c63",  # v4.38.0
        "9b3254085494b55a0f7c4c2b3d2d52cc712ce370",  # v4.39.1
        "33d7b85da1a04171e211befe2c739303b9a4c066",  # v4.39.3
        "915412ff23e8b7659517e607487dbeae018f2934",  # v4.39.5
        "819595899d1cfe1cc8699600736abce75d59edb3",  # v4.39.6
        "536ab0cf61cdc964bbc218ac93b5274e7c297b2c",  # v4.39.7
    },
    "github/codeql-action/analyze": {
        "db488ddef3bf6cb639b32c2e9a7c0a7ea8271d28",  # v4.37.8
        "cdf488f595d80d6e07e03d4674febd5ab45fa938",  # v4.37.9
        "b96794f015dfd88f77b49b1c93e0fa7110f94c63",  # v4.38.0
        "9b3254085494b55a0f7c4c2b3d2d52cc712ce370",  # v4.39.1
        "33d7b85da1a04171e211befe2c739303b9a4c066",  # v4.39.3
        "915412ff23e8b7659517e607487dbeae018f2934",  # v4.39.5
        "819595899d1cfe1cc8699600736abce75d59edb3",  # v4.39.6
        "536ab0cf61cdc964bbc218ac93b5274e7c297b2c",  # v4.39.7
    },
    "github/codeql-action/upload-sarif": {
        "8dca8a82e2fa1a2c8908956f711300f9c4a4f4f6",  # v2 (docker.yml Trivy)
        "db488ddef3bf6cb639b32c2e9a7c0a7ea8271d28",  # v4.37.8
        "cdf488f595d80d6e07e03d4674febd5ab45fa938",  # v4.37.9
        "b96794f015dfd88f77b49b1c93e0fa7110f94c63",  # v4.38.0
        "9b3254085494b55a0f7c4c2b3d2d52cc712ce370",  # v4.39.1
        "33d7b85da1a04171e211befe2c739303b9a4c066",  # v4.39.3
        "915412ff23e8b7659517e607487dbeae018f2934",  # v4.39.5
        "819595899d1cfe1cc8699600736abce75d59edb3",  # v4.39.6
        "536ab0cf61cdc964bbc218ac93b5274e7c297b2c",  # v4.39.7
    },
    "google/osv-scanner-action/osv-scanner-action": {
        "6e4298ebc4db23e847df9b2e2de2939d6f066c67",  # v2.5.1
        "a345acffa64b0eaede81a3d9aae6141214d9c8fc",  # v2.6.0
        "b1d267aea5211fa648d9d442fa64b90dbdcbdd36",  # v2.7.0
        "32d3cd482bdadfb38b186c0ad1b031902d55d932",  # v2.7.1
        "b063649de1d90608953d3544d68935524358a428",  # v2.8.1
    },
    "hadolint/hadolint-action": {
        "06be81baf89a55ffd0e24b8f04a4185738dd3387",  # v3.5.0
    },
    "ossf/scorecard-action": {
        "2d1146689b8cda280b9bc96326124645441f03bc",  # v2.4.4
        "fa7117db83c52d787ae5a89f350999701505d78e",  # v2.5.0
        "23f22cd43608bae7a1f1fa2603d7314dee9538a5",  # v2.6.0
    },
    "pypa/gh-action-pypi-publish": {
        "dc37677b2e1c63e2034f94d8a5b11f265b73ba33",  # v1.14.2
        "7245906fb61fa33a13554f9d5fb856fe61758086",  # v1.14.3
    },
    "softprops/action-gh-release": {
        "efb35369e0ad2afab669f228072c1b0d510eae64",  # v3.0.3
    },
    # Kept so the live selected-actions pattern stays an exact match.
    # Workflows no longer use this Docker Hub image; commitlint runs from package.json.
    "wagoid/commitlint-github-action": {
        "f133a0d95090ef2609192b4a21f54e20af819ea9",  # v6
        "b948419dd99f3fd78a6548d48f94e3df7f6bf3ed",  # v6
    },
    "zizmorcore/zizmor-action": {
        "cc914d7f3750a2d13d75c7f184a1060aa0e9d482",  # v0.6.4
        "85b2b9fb8e3325e7a23d7d0a9d7ba5ae0f999e3e",  # v0.7.1
        "53290badfa369cb0bf7ad16342cb62c2fa47ac7b",  # v0.8.0
        "45d7276c9ca790aabd705e31ca99c6185c3e76dd",  # v0.8.1
        "1b4550e929643b8b26a62303c6bd64814271a4f1",  # v0.9.2
    },
}

ALLOWED_DOCKER_IMAGES: dict[str, set[str]] = {
    "docker://codiumai/pr-agent": {
        "sha256:a5741a479f21d20a9bbeca7847a720f92ac6f427e8dc0920fefa039ecafd5e6f"
    },
}
_GITHUB_OWNED_ACTION_OWNERS = frozenset({"actions", "github"})
_OWN_REPO_WORKFLOW_PREFIX = "SatoryKono/BioactivityDataAcquisition/.github/workflows/"


def selected_actions_patterns(
    allowed_uses: dict[str, set[str]] | None = None,
) -> list[str]:
    """Return GitHub selected-actions patterns for third-party ALLOWED_USES repos.

    SHA-pin enforcement stays in this module. Live `allowed_actions: selected`
    vs this list is reviewed by `github_settings_review.py`, not here.

    Nested actions (``owner/repo/path``) need an explicit pattern: GitHub ``*``
    does not match ``/``.
    """
    uses = ALLOWED_USES if allowed_uses is None else allowed_uses
    patterns: set[str] = set()
    for action in uses:
        # Same-repo reusable workflows are not third-party actions (#11232).
        if action.startswith(_OWN_REPO_WORKFLOW_PREFIX):
            continue
        parts = action.split("/")
        owner = parts[0]
        if owner in _GITHUB_OWNED_ACTION_OWNERS:
            continue
        if len(parts) >= 2:
            patterns.add(f"{owner}/{parts[1]}@*")
        if len(parts) >= 3:
            patterns.add(f"{'/'.join(parts)}@*")
    return sorted(patterns)


USES_PATTERN = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
_USES_VERSION_COMMENT = re.compile(
    r"uses:\s*\S+@(?P<sha>[0-9a-f]{40})\s*#\s*(?P<comment>\S+)"
)
_ALLOWLIST_VERSION_COMMENT = re.compile(
    r"['\"](?P<sha>[0-9a-f]{40})['\"].*?#\s*(?P<comment>\S+)"
)
FULL_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
FULL_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
PIPE_TO_SHELL_PATTERN = re.compile(
    r"(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba)?sh\b",
    re.IGNORECASE,
)
REMOTE_SCRIPT_URL_PATTERN = re.compile(
    r"https?://[^\s\"']+\.(?:sh|ps1)\b",
    re.IGNORECASE,
)


def _iter_composite_action_manifests() -> list[Path]:
    if not COMPOSITE_ACTIONS_DIR.is_dir():
        return []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(
        COMPOSITE_ACTIONS_DIR, followlinks=False
    ):
        dirnames[:] = sorted(
            name for name in dirnames if name not in _COMPOSITE_ACTION_SKIP_DIRS
        )
        for filename in filenames:
            if filename in {"action.yml", "action.yaml"}:
                found.append(Path(dirpath, filename))
    return sorted(found)


def iter_yaml_files() -> list[Path]:
    return [
        *sorted(WORKFLOWS_DIR.glob("*.yml")),
        *sorted(WORKFLOWS_DIR.glob("*.yaml")),
        *_iter_composite_action_manifests(),
    ]


def _parsed_uses_reference(line: str) -> tuple[str, str] | None:
    match = USES_PATTERN.match(line)
    if match is None:
        return None
    uses_ref = match.group(1)
    if uses_ref.startswith(("./", "../")):
        return None
    return uses_ref, uses_ref.partition("@")[0]


def _is_own_repo_reusable_workflow(action: str) -> bool:
    """Allow same-repo reusable workflows pinned by full SHA (#11232)."""
    if not action.startswith(_OWN_REPO_WORKFLOW_PREFIX):
        return False
    workflow_name = action.removeprefix(_OWN_REPO_WORKFLOW_PREFIX)
    if not workflow_name or "/" in workflow_name or "\\" in workflow_name:
        return False
    return (WORKFLOWS_DIR / workflow_name).is_file()


def _validate_allowed_uses_ref(uses_ref: str, action: str) -> str | None:
    if "@" not in uses_ref:
        return f"external action {uses_ref} must include an immutable ref"
    _, _, ref = uses_ref.partition("@")
    if action.startswith(_DOCKER_SCHEME):
        if not FULL_SHA256_DIGEST_PATTERN.fullmatch(ref):
            return f"Docker image {uses_ref} must be pinned by full sha256 digest"
        allowed_refs = ALLOWED_DOCKER_IMAGES.get(action)
        if allowed_refs is None:
            return f"unrecognized Docker image {action}; add an approved digest"
        if ref in allowed_refs:
            return None
        return f"disallowed {uses_ref}; expected one of {sorted(allowed_refs)}"
    if not FULL_SHA_PATTERN.fullmatch(ref):
        return f"external action {uses_ref} must be pinned by full 40-character SHA"
    if _is_own_repo_reusable_workflow(action):
        return None
    allowed_refs = ALLOWED_USES.get(action)
    if allowed_refs is None:
        return f"unrecognized external action {action}; add an approved SHA to ALLOWED_USES"
    if ref in allowed_refs:
        return None
    return f"disallowed {uses_ref}; expected one of {sorted(allowed_refs)}"


def _uses_violations_in_file(file_path: Path) -> list[str]:
    violations: list[str] = []
    rel_path = file_path.relative_to(ROOT)
    for line_no, line in enumerate(
        file_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        parsed = _parsed_uses_reference(line)
        if parsed is None:
            continue
        uses_ref, action = parsed
        violation = _validate_allowed_uses_ref(uses_ref, action)
        if violation is None:
            continue
        violations.append(f"{rel_path}:{line_no}: {violation}")
    return violations


def _allowlist_sha_version_comments() -> dict[str, set[str]]:
    """Read version comments from this module source. Runtime sets drop them."""
    comments: dict[str, set[str]] = {}
    for line in Path(__file__).read_text(encoding="utf-8").splitlines():
        match = _ALLOWLIST_VERSION_COMMENT.search(line)
        if match is None:
            continue
        comments.setdefault(match.group("sha"), set()).add(match.group("comment"))
    return comments


def _conflicting_allowlist_comments(allowlist: dict[str, set[str]]) -> list[str]:
    violations: list[str] = []
    for sha, comments in sorted(allowlist.items()):
        if len(comments) > 1:
            violations.append(
                f"ALLOWED_USES SHA {sha} has conflicting version comments "
                f"{sorted(comments)}"
            )
    return violations


def _workflow_version_comment_violation(
    rel_path: Path,
    line_no: int,
    line: str,
    allowlist: dict[str, set[str]],
) -> str | None:
    """Require a version comment on every non-local full-SHA uses pin (#14207)."""
    parsed = _parsed_uses_reference(line)
    if parsed is None:
        return None
    uses_ref, action = parsed
    if action.startswith(_DOCKER_SCHEME):
        return None
    _, _, ref = uses_ref.partition("@")
    if not FULL_SHA_PATTERN.fullmatch(ref):
        return None

    match = _USES_VERSION_COMMENT.search(line)
    if match is None:
        return (
            f"{rel_path}:{line_no}: SHA {ref} is missing required "
            "version comment (# vX.Y.Z)"
        )
    sha = match.group("sha")
    comment = match.group("comment")
    expected = allowlist.get(sha)
    if expected is None:
        return (
            f"{rel_path}:{line_no}: SHA {sha} comment {comment} has no "
            "ALLOWED_USES version comment"
        )
    if comment not in expected or len(expected) != 1:
        return (
            f"{rel_path}:{line_no}: SHA {sha} comment {comment} != "
            f"ALLOWED_USES {sorted(expected)}"
        )
    return None


def collect_version_comment_mismatches() -> list[str]:
    """Fail when a uses pin lacks a version comment or disagrees with ALLOWED_USES."""
    allowlist = _allowlist_sha_version_comments()
    violations = _conflicting_allowlist_comments(allowlist)
    for file_path in iter_yaml_files():
        rel_path = file_path.relative_to(ROOT)
        for line_no, line in enumerate(
            file_path.read_text(encoding="utf-8").splitlines(), 1
        ):
            violation = _workflow_version_comment_violation(
                rel_path,
                line_no,
                line,
                allowlist,
            )
            if violation is not None:
                violations.append(violation)
    return violations


def _collect_uses_violations() -> list[str]:
    violations: list[str] = []
    for file_path in iter_yaml_files():
        violations.extend(_uses_violations_in_file(file_path))
    return violations


def load_remote_artifacts_policy(path: Path | None = None) -> dict[str, Any]:
    """Load repository-controlled remote executable pins."""
    import yaml

    policy_path = path or REMOTE_ARTIFACTS_FILE
    payload = yaml.safe_load(policy_path.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise RuntimeError(f"Remote artifacts policy must be a mapping: {policy_path}")
    return payload


def _allowed_remote_artifacts(
    policy: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    payload = policy if policy is not None else load_remote_artifacts_policy()
    raw_artifacts = payload.get("artifacts", [])
    if not isinstance(raw_artifacts, list):
        raise RuntimeError("github_actions_remote_artifacts.artifacts must be a list")
    artifacts: list[dict[str, str]] = []
    for entry in raw_artifacts:
        if not isinstance(entry, dict):
            raise RuntimeError("remote artifact entries must be mappings")
        url = entry.get("url")
        digest = entry.get("sha256")
        if not isinstance(url, str) or not url:
            raise RuntimeError("remote artifact url must be a non-empty string")
        if not isinstance(digest, str) or not SHA256_HEX_PATTERN.fullmatch(digest):
            raise RuntimeError(f"remote artifact sha256 must be 64 hex chars: {url}")
        artifacts.append({"url": url, "sha256": digest.lower()})
    return artifacts


def _forbidden_url_substrings(policy: dict[str, Any] | None = None) -> tuple[str, ...]:
    payload = policy if policy is not None else load_remote_artifacts_policy()
    raw = payload.get("forbidden_url_substrings", [])
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise RuntimeError(
            "github_actions_remote_artifacts.forbidden_url_substrings must be a list of strings"
        )
    return tuple(raw)


def remote_download_violations_in_text(
    text: str,
    *,
    rel_path: str,
    policy: dict[str, Any] | None = None,
) -> list[str]:
    """Return integrity violations for remote executable downloads in a workflow."""
    payload = policy if policy is not None else load_remote_artifacts_policy()
    violations: list[str] = []
    lowered = text.lower()
    for needle in _forbidden_url_substrings(payload):
        if needle.lower() in lowered:
            violations.append(
                f"{rel_path}: forbidden mutable installer URL substring {needle!r}"
            )
    if PIPE_TO_SHELL_PATTERN.search(text):
        violations.append(
            f"{rel_path}: pipe-to-shell remote download is forbidden; pin and checksum the artifact"
        )
    allowed = _allowed_remote_artifacts(payload)
    allowed_urls = {item["url"] for item in allowed}
    for match in REMOTE_SCRIPT_URL_PATTERN.finditer(text):
        url = match.group(0)
        if url not in allowed_urls:
            violations.append(
                f"{rel_path}: unpinned remote script download {url}; add integrity metadata"
            )
    for artifact in allowed:
        if artifact["url"] not in text:
            continue
        if artifact["sha256"] not in lowered:
            violations.append(
                f"{rel_path}: remote artifact {artifact['url']} is missing pinned sha256 "
                f"{artifact['sha256']}"
            )
    return violations


def _collect_remote_download_violations() -> list[str]:
    policy = load_remote_artifacts_policy()
    violations: list[str] = []
    for file_path in iter_yaml_files():
        rel_path = file_path.relative_to(ROOT).as_posix()
        text = file_path.read_text(encoding="utf-8")
        violations.extend(
            remote_download_violations_in_text(text, rel_path=rel_path, policy=policy)
        )
    return violations


def _report_violations(violations: list[str]) -> int:
    if not violations:
        print("GitHub Actions runtime policy check passed.")
        return 0
    sys.stderr.write("GitHub Actions runtime policy violations found:\n")
    for violation in violations:
        sys.stderr.write(f"- {violation}\n")
    return 1


_BLOCKING_OSV_SEVERITIES = frozenset({"HIGH", "CRITICAL"})
_CVSS_HIGH = 7.0
_CVSS_CRITICAL = 9.0
_CVSS_AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
_CVSS_AC = {"L": 0.77, "H": 0.44}
_CVSS_PR_UNCHANGED = {"N": 0.85, "L": 0.62, "H": 0.27}
_CVSS_PR_CHANGED = {"N": 0.85, "L": 0.68, "H": 0.50}
_CVSS_UI = {"N": 0.85, "R": 0.62}
_CVSS_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}


def _cvss_roundup(value: float) -> float:
    return math.ceil(value * 10 - 1e-9) / 10 if value > 0 else 0.0


def _cvss_from_vector(vector: str) -> float | None:
    if not vector.startswith("CVSS:3"):
        return None
    parts = {
        item.split(":", 1)[0]: item.split(":", 1)[1]
        for item in vector.split("/")[1:]
        if ":" in item
    }
    try:
        scope = parts["S"]
        pr_map = _CVSS_PR_CHANGED if scope == "C" else _CVSS_PR_UNCHANGED
        exploitability = (
            8.22
            * _CVSS_AV[parts["AV"]]
            * _CVSS_AC[parts["AC"]]
            * pr_map[parts["PR"]]
            * _CVSS_UI[parts["UI"]]
        )
        isc = 1 - (
            (1 - _CVSS_CIA[parts["C"]])
            * (1 - _CVSS_CIA[parts["I"]])
            * (1 - _CVSS_CIA[parts["A"]])
        )
        if scope == "U":
            impact = 6.42 * isc
        else:
            impact = 7.52 * (isc - 0.029) - 3.25 * (isc - 0.02) ** 15
    except KeyError:
        return None
    if impact <= 0:
        return 0.0
    if scope == "U":
        return _cvss_roundup(min(exploitability + impact, 10.0))
    return _cvss_roundup(min(1.08 * (exploitability + impact), 10.0))


def _cvss_numeric(score: object) -> float | None:
    if isinstance(score, (int, float)):
        return float(score)
    if not isinstance(score, str):
        return None
    stripped = score.strip()
    try:
        return float(stripped)
    except ValueError:
        return _cvss_from_vector(stripped)


def _label_from_cvss(cvss: float) -> str:
    if cvss >= _CVSS_CRITICAL:
        return "CRITICAL"
    if cvss >= _CVSS_HIGH:
        return "HIGH"
    if cvss >= 4.0:
        return "MEDIUM"
    if cvss > 0:
        return "LOW"
    return "UNKNOWN"


def _normalize_severity_label(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    label = raw.strip().upper()
    if label == "MODERATE":
        return "MEDIUM"
    if label in {"CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"}:
        return label
    return None


def _vulnerability_severity(vuln: dict[str, Any]) -> str:
    database_specific = vuln.get("database_specific")
    if isinstance(database_specific, dict):
        labeled = _normalize_severity_label(database_specific.get("severity"))
        if labeled is not None:
            return labeled
    for item in vuln.get("severity") or []:
        if not isinstance(item, dict):
            continue
        labeled = _normalize_severity_label(item.get("severity"))
        if labeled is not None:
            return labeled
        cvss = _cvss_numeric(item.get("score"))
        if cvss is not None:
            return _label_from_cvss(cvss)
    return "UNKNOWN"


def _osv_package_identity(package: dict[str, Any]) -> tuple[str, str]:
    package_metadata = package.get("package")
    if not isinstance(package_metadata, dict):
        return "unknown", "?"
    return (
        str(package_metadata.get("name") or "unknown"),
        str(package_metadata.get("version") or "?"),
    )


def _blocking_vulnerability_finding(
    vuln: dict[str, Any],
    *,
    package_name: str,
    package_version: str,
) -> str | None:
    severity = _vulnerability_severity(vuln)
    if severity not in _BLOCKING_OSV_SEVERITIES and severity != "UNKNOWN":
        return None
    vulnerability_id = str(vuln.get("id") or "unknown-id")
    return f"{vulnerability_id} {severity} {package_name}=={package_version}"


def _blocking_package_findings(package: dict[str, Any]) -> list[str]:
    vulnerabilities = package.get("vulnerabilities")
    if not isinstance(vulnerabilities, list):
        return []
    package_name, package_version = _osv_package_identity(package)
    findings: list[str] = []
    for vulnerability in vulnerabilities:
        if not isinstance(vulnerability, dict):
            continue
        finding = _blocking_vulnerability_finding(
            vulnerability,
            package_name=package_name,
            package_version=package_version,
        )
        if finding is not None:
            findings.append(finding)
    return findings


def _blocking_result_findings(result: dict[str, Any]) -> list[str]:
    packages = result.get("packages")
    if not isinstance(packages, list):
        return []
    findings: list[str] = []
    for package in packages:
        if isinstance(package, dict):
            findings.extend(_blocking_package_findings(package))
    return findings


def collect_blocking_osv_findings(payload: dict[str, Any]) -> list[str]:
    """Return HIGH/CRITICAL (or unknown-severity) OSV finding summaries."""
    results = payload.get("results")
    if not isinstance(results, list):
        return ["OSV JSON missing results array"]
    findings: list[str] = []
    for result in results:
        if isinstance(result, dict):
            findings.extend(_blocking_result_findings(result))
    return findings


def gate_osv_json(path: Path) -> int:
    """Fail closed on HIGH/CRITICAL/unknown OSV findings; Medium/Low do not fail."""
    if not path.is_file():
        sys.stderr.write(f"OSV results file missing: {path}\n")
        return 1
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"OSV results are not valid JSON: {exc}\n")
        return 1
    if not isinstance(payload, dict):
        sys.stderr.write("OSV results JSON must be an object\n")
        return 1
    findings = collect_blocking_osv_findings(payload)
    if not findings:
        print("OSV HIGH/CRITICAL gate passed.")
        return 0
    sys.stderr.write("OSV HIGH/CRITICAL findings:\n")
    for finding in findings:
        sys.stderr.write(f"- {finding}\n")
    return 1


PIN_REGISTRY_PATH = "configs/quality/reusable_action_pins.yaml"
PIN_WORKFLOW_PATHS: tuple[str, ...] = (".github/workflows/pr-required.yml",)
_PIN_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_LOCAL_ACTION_PREFIX = (".github", "actions")
_PUBLIC_DIAGNOSTIC = re.compile(r"[A-Za-z0-9_./:@!=+(), \-]{1,2000}\Z")
_SECRET_DIAGNOSTIC = re.compile(r"(?i)secrets?[._]")
_REDACTED_DIAGNOSTIC = "[redacted-diagnostic]"


_DIAGNOSTIC_CODES: tuple[str, ...] = (
    "missing path",
    "unreadable path",
    "empty YAML",
    "malformed YAML",
    "malformed registry pin",
    "malformed registry",
    "ambiguous duplicate registry entry",
    "duplicate registry entry",
    "is not pinned to a full 40-hex commit SHA",
    "is not pinned with a single @ref",
    "unknown",
    "local action must be a ./ path",
    "local action must not carry a ref",
    "local action escapes the repository",
    "local action must live under ./.github/actions/",
    "local action escapes .github/actions",
    "has no action.yml or action.yaml",
    "uses is not a non-empty string",
    "step uses a reusable workflow",
    "steps must be a list",
    "must be a mapping",
    "uses is not a reusable workflow path",
    "mixes reusable uses with steps",
    "has neither uses nor steps",
    "malformed workflow",
    "jobs must be a mapping",
    "is absent from ALLOWED_USES",
    "is not an ALLOWED_USES pin",
    "no workflow paths to check",
    "SHA",
)


def _public_diagnostic(error: str) -> str:
    """Return a fixed code. The logged value is never the input string."""
    if (
        _SECRET_DIAGNOSTIC.search(error) is not None
        or _PUBLIC_DIAGNOSTIC.fullmatch(error) is None
    ):
        return _REDACTED_DIAGNOSTIC
    for code in _DIAGNOSTIC_CODES:
        if code in error:
            return code
    return _REDACTED_DIAGNOSTIC


def _emit_pin_errors(errors: list[str]) -> None:
    for error in errors:
        print(_public_diagnostic(error), file=sys.stderr)


def _read_pin_yaml(path: Path, errors: list[str]) -> object | None:
    if not path.is_file():
        errors.append(f"missing path: {path}")
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"unreadable path: {path}: {exc}")
        return None
    if not text.strip():
        errors.append(f"empty YAML: {path}")
        return None
    import yaml

    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f":{mark.line + 1}:{mark.column + 1}" if mark is not None else ""
        errors.append(f"malformed YAML: {path}{location}")
        return None


def _pin_entry(entry: object, index: int, errors: list[str]) -> tuple[str, str] | None:
    if not isinstance(entry, dict):
        errors.append(f"malformed registry pin {index}: entry must be a mapping")
        return None
    path = entry.get("path")
    sha = entry.get("sha")
    if not isinstance(path, str) or not path or path != path.strip():
        errors.append(
            f"malformed registry pin {index}: path must be a non-empty string"
        )
        return None
    if not isinstance(sha, str) or _PIN_SHA_RE.fullmatch(sha) is None:
        errors.append(
            f"malformed registry pin {index}: sha must be a 40-hex commit SHA"
        )
        return None
    return path, sha


def _pins_from_document(document: object, errors: list[str]) -> dict[str, str] | None:
    if not isinstance(document, dict):
        errors.append("malformed registry: root must be a mapping")
        return None
    pins = document.get("pins")
    if not isinstance(pins, list):
        errors.append("malformed registry: pins must be a list")
        return None
    resolved: dict[str, str] = {}
    for index, entry in enumerate(pins):
        parsed = _pin_entry(entry, index, errors)
        if parsed is None:
            continue
        path, sha = parsed
        previous = resolved.get(path)
        if previous is None:
            resolved[path] = sha
            continue
        if previous != sha:
            errors.append(f"ambiguous duplicate registry entry: {path}")
            continue
        errors.append(f"duplicate registry entry: {path}")
    return resolved


def _load_pin_registry(path: Path, errors: list[str]) -> dict[str, str] | None:
    before = len(errors)
    document = _read_pin_yaml(path, errors)
    if document is None:
        return None
    resolved = _pins_from_document(document, errors)
    if len(errors) != before or resolved is None:
        return None
    return resolved


def _split_pinned_ref(uses: str) -> tuple[str, str] | None:
    if uses.count("@") != 1:
        return None
    path, sha = uses.split("@", 1)
    if not path or not sha:
        return None
    return path, sha


def _check_registry_pin(
    uses: str,
    registry: dict[str, str],
    errors: list[str],
    kind: str,
) -> None:
    parsed = _split_pinned_ref(uses)
    if parsed is None:
        errors.append(f"{kind} {uses} is not pinned with a single @ref")
        return
    path, sha = parsed
    if _PIN_SHA_RE.fullmatch(sha) is None:
        errors.append(f"{kind} {uses} is not pinned to a full 40-hex commit SHA")
        return
    expected = registry.get(path)
    if expected is None:
        errors.append(f"unknown {kind} path {path}")
        return
    if expected != sha:
        errors.append(f"{kind} {path} SHA {sha} != registry {expected}")


def _check_local_action(uses: str, repo_root: Path, errors: list[str]) -> None:
    if not uses.startswith("./"):
        errors.append(f"local action must be a ./ path: {uses}")
        return
    if "@" in uses:
        errors.append(f"local action must not carry a ref: {uses}")
        return
    relative = Path(uses[2:])
    if relative.is_absolute() or ".." in relative.parts:
        errors.append(f"local action escapes the repository: {uses}")
        return
    if relative.parts[:2] != _LOCAL_ACTION_PREFIX or len(relative.parts) < 3:
        errors.append(f"local action must live under ./.github/actions/: {uses}")
        return
    root = repo_root.resolve()
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root / ".github" / "actions")
    except ValueError:
        errors.append(f"local action escapes .github/actions: {uses}")
        return
    manifest_names = ("action.yml", "action.yaml")
    if any((candidate / name).is_file() for name in manifest_names):
        return
    errors.append(f"local action {uses} has no action.yml or action.yaml")


def _check_docker_pin(where: str, errors: list[str]) -> None:
    errors.append(
        f"{where} docker reference is not an external action or reusable workflow pin"
    )


def _check_step_uses(
    uses: object,
    where: str,
    registry: dict[str, str],
    repo_root: Path,
    errors: list[str],
) -> None:
    if not isinstance(uses, str) or not uses or uses != uses.strip():
        errors.append(f"{where} uses is not a non-empty string")
        return
    if uses.startswith(_DOCKER_SCHEME):
        _check_docker_pin(where, errors)
        return
    if uses.startswith(("./", "../")):
        _check_local_action(uses, repo_root, errors)
        return
    if "/.github/workflows/" in uses:
        errors.append(f"{where} step uses a reusable workflow; put uses on the job")
        return
    _check_registry_pin(uses, registry, errors, "external action")


def _check_pin_steps(
    steps: object,
    job_name: str,
    registry: dict[str, str],
    repo_root: Path,
    errors: list[str],
) -> None:
    if not isinstance(steps, list):
        errors.append(f"job {job_name} steps must be a list")
        return
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"job {job_name} step {index} must be a mapping")
            continue
        if "uses" not in step:
            continue
        _check_step_uses(
            step.get("uses"),
            f"job {job_name} step {index}",
            registry,
            repo_root,
            errors,
        )


def _check_reusable_uses(
    uses: object,
    job_name: str,
    registry: dict[str, str],
    errors: list[str],
) -> None:
    if not isinstance(uses, str) or not uses or uses != uses.strip():
        errors.append(f"job {job_name} uses is not a non-empty string")
        return
    if uses.startswith(_DOCKER_SCHEME):
        _check_docker_pin(f"job {job_name}", errors)
        return
    if uses.startswith(("./", "../")):
        errors.append(
            f"job {job_name} reusable workflow {uses} must be owner/repo/.github/workflows/"
            "file.yml@<40-hex SHA>"
        )
        return
    if "/.github/workflows/" not in uses:
        errors.append(f"job {job_name} uses is not a reusable workflow path")
        return
    _check_registry_pin(uses, registry, errors, "reusable workflow")


def _check_pin_job(
    job_name: str,
    job: object,
    registry: dict[str, str],
    repo_root: Path,
    errors: list[str],
) -> None:
    if not isinstance(job, dict):
        errors.append(f"job {job_name} must be a mapping")
        return
    has_uses = "uses" in job
    has_steps = "steps" in job
    if has_uses and has_steps:
        errors.append(f"job {job_name} mixes reusable uses with steps")
        return
    if has_uses:
        _check_reusable_uses(job.get("uses"), job_name, registry, errors)
        return
    if not has_steps:
        errors.append(f"job {job_name} has neither uses nor steps")
        return
    _check_pin_steps(job.get("steps"), job_name, registry, repo_root, errors)


def _check_pin_workflow(
    path: Path,
    registry: dict[str, str],
    repo_root: Path,
    errors: list[str],
) -> None:
    document = _read_pin_yaml(path, errors)
    if not isinstance(document, dict):
        if document is not None:
            errors.append(f"malformed workflow: {path} root must be a mapping")
        return
    jobs = document.get("jobs")
    if not isinstance(jobs, dict):
        errors.append(f"malformed workflow: {path} jobs must be a mapping")
        return
    for job_name, job in jobs.items():
        _check_pin_job(str(job_name), job, registry, repo_root, errors)


def allowlist_pin_disagreements(registry: dict[str, str]) -> list[str]:
    """Fail when a pr-required registry pin is outside ALLOWED_USES."""
    errors: list[str] = []
    for path, sha in sorted(registry.items()):
        allowed = ALLOWED_USES.get(path)
        if allowed is None:
            errors.append(f"registry path {path} is absent from ALLOWED_USES")
            continue
        if sha not in allowed:
            errors.append(f"registry {path} SHA {sha} is not an ALLOWED_USES pin")
    return errors


def check_pins(
    registry_path: str | Path,
    workflow_paths: Sequence[str | Path],
    *,
    repo_root: Path | None = None,
    enforce_allowed_uses: bool = False,
) -> bool:
    """Return whether every inspected uses reference matches the pin contract.

    fast-governance executes this file from a checkout of the default branch,
    then removes that checkout. The pull request tree cannot replace this
    checker. The workflow file for pull_request is still the merge ref, so
    the check is not a full trust boundary. Local action.yml existence does
    not prove the action contents are trusted. #12046 stays open until an
    org ruleset forces that workflow from the default branch.
    """
    errors: list[str] = []
    root = Path.cwd() if repo_root is None else repo_root
    if not workflow_paths:
        errors.append("no workflow paths to check")
    registry = _load_pin_registry(Path(registry_path), errors)
    if registry is not None:
        if enforce_allowed_uses:
            errors.extend(allowlist_pin_disagreements(registry))
        for workflow_path in workflow_paths:
            _check_pin_workflow(Path(workflow_path), registry, root, errors)
    _emit_pin_errors(errors)
    return not errors


def pr_required_pin_main(argv: list[str] | None = None) -> int:
    """Check pr-required pins. `--check` is the CI flag; omitting it still checks."""
    parser = argparse.ArgumentParser(
        description=(
            "Fail closed unless pr-required.yml pins match the trusted registry. "
            "This is repo-side consistency, not an independent trust boundary."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run the pin check. The check also runs when this flag is omitted.",
    )
    args = parser.parse_args(argv)
    mode = "--check" if args.check else "default"
    if not check_pins(
        PIN_REGISTRY_PATH,
        PIN_WORKFLOW_PATHS,
        enforce_allowed_uses=True,
    ):
        return 1
    print(f"Pin check passed ({mode}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--pr-required-pins"]:
        return pr_required_pin_main(args[1:])
    if args[:1] == ["--osv-json"]:
        if len(args) != 2:
            sys.stderr.write(
                "usage: check_github_actions_runtime_policy.py --osv-json PATH\n"
            )
            return 2
        return gate_osv_json(Path(args[1]))
    return _report_violations(
        [
            *_collect_uses_violations(),
            *_collect_remote_download_violations(),
            *collect_version_comment_mismatches(),
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
