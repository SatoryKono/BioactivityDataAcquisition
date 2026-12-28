"""Fail-closed contracts for #9029 / #9031 / #9030."""

from __future__ import annotations

import re
import json
import tomllib
from pathlib import Path

import pytest

from tests.helpers.secret_fingerprints import assert_no_historical_neo4j_passwords

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]


def _read(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def _docker_identity(raw: str) -> tuple[int, int]:
    parts = raw.split(":")
    assert len(parts) == 2

    def _component(value: str) -> int:
        if value == "root":
            return 0
        assert re.fullmatch(r"(?:0|[1-9][0-9]*)", value), value
        return int(value)

    return _component(parts[0]), _component(parts[1])


def test_readme_mcp_env_example_has_no_neo4j_password_literal() -> None:
    readme = _read("README.md")
    assert_no_historical_neo4j_passwords(readme)
    assert "NEO4J_AUTH=" in readme


def test_security_md_incorrect_example_is_not_credential_shaped() -> None:
    text = _read(".github/SECURITY.md")
    assert "sk-1234567890" not in text
    assert "sk-EXAMPLE_DO_NOT_USE" in text


def test_gitleaks_does_not_allowlist_live_sk_or_hex_tokens() -> None:
    text = _read(".gitleaks.toml")
    assert "'''sk-[a-zA-Z0-9]+'''" not in text
    assert "'''[a-f0-9]{40}'''" not in text
    assert "tests/fixtures/" in text
    assert "msk-[a-zA-Z0-9]+" in text


def _precision_metadata_allowed(path: str, line: str) -> bool:
    rules = tomllib.loads(_read(".gitleaks.toml"))["rules"]
    generic = next(rule for rule in rules if rule["id"] == "generic-api-key")
    entries = [
        entry
        for entry in generic["allowlists"]
        if entry["description"].startswith("Reviewed #12474")
    ]
    assert len(entries) == 3
    for entry in entries:
        assert entry["condition"] == "AND"
        assert entry["regexTarget"] == "line"
    return any(
        any(re.search(pattern, path) for pattern in entry["paths"])
        and any(re.search(pattern, line) for pattern in entry["regexes"])
        for entry in entries
    )


def test_gitleaks_accepts_reviewed_source_identity_and_response_metadata() -> None:
    inventory_path = "configs/quality/external_resource_inventory.json"
    inventory = json.loads(_read(inventory_path))
    source = "src/bioetl/application/composite/dependency_key_resolvers.py"
    line = (
        json.dumps(source) + ": " + json.dumps(inventory["source_files"][source]) + ","
    )
    assert _precision_metadata_allowed(inventory_path, line)
    auth_source = "src/bioetl/domain/exceptions/internal_auth.py"
    auth_oid = inventory["source_files"][auth_source]
    # Chunk the reviewed blob OID so gitleaks does not treat the literal as a key.
    expected_auth_oid = "".join(
        ("c9b834e862", "9743df02df", "5bfc1cfe58", "276ad04d34")
    )
    assert auth_oid == expected_auth_oid
    auth_line = json.dumps(auth_source) + ": " + json.dumps(auth_oid) + ","
    assert _precision_metadata_allowed(inventory_path, auth_line)
    ignore = _read(".gitleaksignore")
    ignore_lines = ignore.splitlines()
    expected_inventory_fingerprint = (
        "9e75ee1b4def9bb72adfd5ea91aa567affb0bc52:"
        "configs/quality/external_resource_inventory.json:"
        "generic-api-key:2831"
    )
    assert expected_inventory_fingerprint in ignore_lines
    # Historical PR-range finding on the contiguous OID assert in e77300b92366.
    expected_test_fingerprint = (
        "e77300b92366a8aaac2a68a2408a87d5557542bf:"
        "tests/architecture/test_secret_shape_and_operator_guide_contracts.py:"
        "generic-api-key:85"
    )
    assert expected_test_fingerprint in ignore_lines
    assert _precision_metadata_allowed(inventory_path, "\n" + line)
    assert not _precision_metadata_allowed(inventory_path, "prefix" + line)
    assert not _precision_metadata_allowed(inventory_path, line + "suffix")
    assert not _precision_metadata_allowed(
        inventory_path, line + '\n"api_key": "unexpected"'
    )
    assert not _precision_metadata_allowed("other/" + inventory_path, line)
    for filename, header in (
        ("uniprot_headers.txt", "x-api-deployment-date"),
        ("semanticscholar_headers.txt", "x-amz-apigw-id"),
    ):
        path = "reports/evidence/12461/" + filename
        actual = next(
            line
            for line in _read(path).splitlines()
            if line.lower().startswith(header + ":")
        )
        assert _precision_metadata_allowed(path, actual)
        assert _precision_metadata_allowed(path, "\n" + actual)
        assert not _precision_metadata_allowed("other/" + path, actual)


@pytest.mark.parametrize(
    "path",
    [
        "configs/quality/external_resource_inventory.json",
        "reports/evidence/12461/uniprot_headers.txt",
        "reports/evidence/12461/semanticscholar_headers.txt",
    ],
)
def test_gitleaks_precision_never_excludes_credential_assignments(path: str) -> None:
    value = "".join(
        ("7e91", "c4a6", "b308", "f2d5", "a947", "d10c", "e6b8", "039f", "2c75", "a461")
    )
    for name in ("api_key", "access_token", "authorization"):
        assert not _precision_metadata_allowed(
            path, json.dumps(name) + ': "' + value + '"'
        )
    # Even the allowed source-path key cannot hide an arbitrary 40-hex credential.
    source = "src/bioetl/application/composite/dependency_key_resolvers.py"
    assert not _precision_metadata_allowed(
        path, json.dumps(source) + ': "' + value + '"'
    )


def _rf113_key_set_digest_allowed(path: str, line: str) -> bool:
    rules = tomllib.loads(_read(".gitleaks.toml"))["rules"]
    generic = next(rule for rule in rules if rule["id"] == "generic-api-key")
    entries = [
        entry
        for entry in generic["allowlists"]
        if entry["description"].startswith("Reviewed #14628")
    ]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["condition"] == "AND"
    assert entry["regexTarget"] == "line"
    assert not entry.get("commits")
    assert not entry.get("stopwords")
    return any(re.search(pattern, path) for pattern in entry["paths"]) and any(
        re.search(pattern, line) for pattern in entry["regexes"]
    )


def test_gitleaks_allows_only_reviewed_rf113_key_set_digests() -> None:
    # Chunk the reviewed digest so gitleaks does not treat the literal as a key.
    digest = "".join(
        (
            "7069f024",
            "7c7b9596",
            "3c888459",
            "91cf60ab",
            "58061280",
            "c6faca09",
            "20a542fe",
            "f5815661",
        )
    )
    path = "reports/evidence/14628/candidate-baseline.json"
    line = '      "key_set_sha256": "' + digest + '",'
    assert _rf113_key_set_digest_allowed(path, line)
    assert _rf113_key_set_digest_allowed(path, "\n" + line)
    assert not _rf113_key_set_digest_allowed("other/" + path, line)
    assert not _rf113_key_set_digest_allowed(path, "prefix" + line)
    assert not _rf113_key_set_digest_allowed(path, '      "api_key": "' + digest + '",')
    other = "".join(("7e91c4a6", "b308f2d5", "a947d10c", "e6b8039f", "2c75a461"))
    assert not _rf113_key_set_digest_allowed(
        path, '      "key_set_sha256": "' + other + '",'
    )


def test_gitleaks_ignore_covers_reviewed_15211_false_positives() -> None:
    ignore = _read(".gitleaksignore")
    header = (
        "# Issue #15211: reviewed Nightly full-history generic-api-key false positives."
    )
    assert header in ignore
    followup_header = (
        "# PR #15424 / issue #15423: owner-approved reviewed immutable false positives."
    )
    section, separator, followup = ignore.split(header, 1)[1].partition(
        followup_header
    )
    assert separator == followup_header
    followup_fingerprints = [
        line for line in followup.splitlines() if line and not line.startswith("#")
    ]
    # Exact owner-approved historical digest fingerprints; no additional findings.
    reviewed_commit = "".join(("97e9b1b062", "693998688d", "3bdee577cd", "b58b716ae8"))
    reviewed_path = "configs/quality/external_resource_inventory.json"
    assert followup_fingerprints == [
        f"{reviewed_commit}:{reviewed_path}:generic-api-key:{line}"
        for line in (3186, 13293)
    ]
    fingerprints = [
        line for line in section.splitlines() if line and not line.startswith("#")
    ]
    assert len(fingerprints) == 194
    assert len(set(fingerprints)) == 194
    reviewed_paths = {
        ".tmp-py/temp/inv_after.json",
        ".tmp-py/temp/inv_before.json",
        "configs/quality/external_resource_inventory.json",
        "configs/reference/iuphar/candidate-v4/cascade-v1.jsonl",
        "docs/03-guides/dashboards/evidence/operator-header-v3-14879.json",
        "reports/evidence/13858/protocol.json",
        "reports/evidence/14011/readback-receipt.json",
        "reports/evidence/14795/summary.json",
        "reports/evidence/14800/input-manifest.json",
        "reports/evidence/14803/input-manifest.json",
        "reports/evidence/14806/input-manifest.json",
        "reports/evidence/14807/inventory.json",
        "reports/evidence/14807/run.json",
        "reports/evidence/14848/migration.json",
        "reports/evidence/14856/inventory.json",
        "reports/evidence/14902/manifest.json",
        "reports/evidence/14903/manifest.json",
        "reports/evidence/14904/manifest.json",
        "reports/evidence/14905/manifest.json",
        "reports/evidence/14906/manifest.json",
        "reports/evidence/14907/manifest.json",
        "reports/evidence/14908/manifest.json",
        "reports/evidence/15153/control-criterion-v1/manifest.json",
        "reports/evidence/15154/physical-workflow-1-provenance.json",
        "reports/evidence/15156/replacement-criterion-v1/proposal-manifest.json",
        "reports/evidence/15156/rf005-physical-cohort-summary.json",
        "reports/evidence/target-gold-v13/appendix-a-cohort-v1.json",
        "reports/evidence/target-gold-v13/ec-candidates-14884.csv",
        "reports/evidence/target-gold-v13/rf003a-review.csv",
        "reports/evidence/target-gold-v13/rf005b-qualification.json",
        "src/iuphar_target_class/rf115_reference_inventory.py",
        "tests/unit/infrastructure/adapters/iuphar/test_v37_offline_profile.py",
        "tests/unit/iuphar_target_class/test_rf005b_writer_qualification.py",
        "tests/unit/iuphar_target_class/test_rf108_technical_14792.py",
    }
    pattern = re.compile(r"^[0-9a-f]{40}:(?P<path>.+):generic-api-key:[1-9][0-9]*$")
    seen_paths = set()
    for fingerprint in fingerprints:
        match = pattern.fullmatch(fingerprint)
        assert match is not None, fingerprint
        path = match.group("path")
        assert path in reviewed_paths
        seen_paths.add(path)
    assert seen_paths == reviewed_paths
    # Representative fingerprints, with commit IDs chunked so this test file
    # does not itself become a generic-api-key finding.
    expected = {
        "".join(("2c2b76c7b8", "a30fb2256e", "9a171a8f83", "5062970cdc"))
        + ":.tmp-py/temp/inv_before.json:generic-api-key:2274",
        "".join(("d171167656", "c317fbc581", "599fee356c", "9efa921e5b"))
        + ":reports/evidence/14856/inventory.json:generic-api-key:219",
        "".join(("c8d690f34d", "38aae6b81a", "5acf37e6aa", "7586ba64fa"))
        + ":docs/03-guides/dashboards/evidence/operator-header-v3-14879.json:generic-api-key:45",
        "".join(("208cc25501", "1b99f3cdd3", "a25eff3a73", "df91b68fad"))
        + ":configs/reference/iuphar/candidate-v4/cascade-v1.jsonl:generic-api-key:400",
    }
    assert expected <= set(fingerprints)
    lowered = ignore.lower()
    for needle in ("ghp_", "github_pat_", "akia", "sk-"):
        assert needle not in lowered


def test_commitlint_does_not_ignore_nonconventional_headers() -> None:
    text = _read("commitlint.config.mjs")
    # Git-style merge subjects only (word-boundary, case-insensitive). Do not
    # swallow `mergeable` or other nonconventional types.
    assert "/^merge\\b/i" in text
    assert "historical commits that cannot be rewritten" not in text
    assert (
        "feat|fix|refactor|docs|test|chore|perf|ci|build|style|revert)[(:]" not in text
    )


def test_runtime_dockerfile_does_not_shadow_installed_wheel() -> None:
    text = _read("Dockerfile.bioetl")
    assert "PYTHONPATH=/app/src" not in text
    assert "COPY --chown=root:root src/ ./src/" not in text
    configs_copies = [
        line
        for line in text.splitlines()
        if line.startswith("COPY ") and " configs/ ./configs/" in line
    ]
    assert len(configs_copies) == 1
    configs_copy = configs_copies[0]
    owner = re.search(r"--chown=([^\s]+)", configs_copy)
    assert owner is not None
    assert _docker_identity(owner.group(1)) == (0, 0)
    with pytest.raises(AssertionError):
        _docker_identity("00:0")
    assert 'ENTRYPOINT ["bioetl"]' in text


def test_getting_started_data_permissions_are_least_privilege() -> None:
    text = _read("docs/03-guides/getting-started.md")
    assert "chmod -R 755 data/" not in text
    assert "chmod -R u+rwX,go-rwx data/" in text


def test_date_handling_guide_uses_last_calendar_day() -> None:
    text = _read("docs/03-guides/date-handling.md")
    assert "2024-03-30" not in text
    assert "2024-03-31" in text


def test_pipeline_configuration_chembl_example_matches_live_rate_limit() -> None:
    text = _read("docs/03-guides/pipeline-configuration.md")
    assert "requests_per_second: 0.1" in text
    assert "burst: 1" in text
    assert "max_url_length: 1000" in text or "max_url_length: 2000" in text
