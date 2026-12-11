"""Owning tests for the opt-in Architecture comparison."""

from pathlib import Path

import pytest

from scripts.engineering.ci.architecture_pilot import (
    _JUNIT_PARALLEL,
    parse_junit,
    partition_modules,
    read_evidence,
    require_parity,
)

pytestmark = pytest.mark.unit


def test_partition_preserves_modules_and_balances_largest_first() -> None:
    a, b, c, new = (f"tests/architecture/test_{key}.py" for key in "abcn")
    weights = {a: 7.0, b: 5.0, c: 3.0}
    assert partition_modules([new, b, a, c], weights) == [[a, new], [b, c]]
    assert partition_modules([c, b, new, a], weights) == [[a, new], [b, c]]


def test_partition_rejects_duplicate_or_external_paths() -> None:
    a = "tests/architecture/test_a.py"
    for paths in ([a, a], [a, "tests/architecture/../test_a.py"]):
        with pytest.raises(ValueError, match="unique Architecture"):
            partition_modules(paths, {})


def test_junit_checks_counts_and_case_identity(tmp_path: Path) -> None:
    template = (
        '<testsuites><testsuite tests="{}" failures="0" errors="0" skipped="1">'
        '<testcase classname="test_m" name="test_case"><skipped/></testcase>'
        "</testsuite></testsuites>"
    )
    good = template.format(1).encode("utf-8")
    assert parse_junit(good, source="fixture") == {("test_m", "test_case"): "skipped"}
    with pytest.raises(ValueError, match="totals"):
        parse_junit(template.format(2).encode("utf-8"), source="fixture")
    role_dir = tmp_path / "baseline"
    role_dir.mkdir()
    (role_dir / _JUNIT_PARALLEL).write_bytes(good)
    assert read_evidence("baseline", _JUNIT_PARALLEL, root=tmp_path) == {
        ("test_m", "test_case"): "skipped"
    }
    with pytest.raises(ValueError, match="Unsupported Architecture evidence"):
        read_evidence("baseline", "../outside.xml", root=tmp_path)


def test_parity_rejects_missing_duplicate_and_changed_cases() -> None:
    first = {("a", "case"): "passed"}
    second = {("b", "case"): "skipped"}
    serial = {("s", "case"): "passed"}
    parallel = first | second
    require_parity(parallel, serial, [first, second], serial)
    with pytest.raises(ValueError, match="nonempty"):
        require_parity(parallel, serial, [first], serial)
    with pytest.raises(ValueError, match="Duplicate"):
        require_parity(parallel, serial, [first, parallel], serial)
    with pytest.raises(ValueError, match="changed=1"):
        require_parity(parallel, serial, [first, {("b", "case"): "passed"}], serial)
    with pytest.raises(ValueError, match="serial"):
        require_parity(parallel, serial, [first, second], first)


def test_workflow_is_manual_and_requires_all_exact_attempt_receipts() -> None:
    from yaml import safe_load

    workflow = safe_load(
        Path(".github/workflows/architecture-timing-pilot.yml").read_text(
            encoding="utf-8"
        ),
    )
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    stock = safe_load(
        Path(".github/workflows/pr-required.yml").read_text(encoding="utf-8")
    )
    assert (
        workflow["env"]["BIOETL_ARTIFACT_TEST_SELECTION"]
        == stock["env"]["BIOETL_ARTIFACT_TEST_SELECTION"]
        == "ci"
    )
    assert set(workflow["jobs"]) == {"sample", "parity"}
    sample = workflow["jobs"]["sample"]
    parity = workflow["jobs"]["parity"]
    assert sample["strategy"]["matrix"]["role"] == ["baseline", "shard-0", "shard-1"]
    assert sample["strategy"]["fail-fast"] is False
    assert parity["needs"] == "sample"
    assert "always()" in parity["if"]
    assert parity["steps"][0]["run"] == 'test "$SAMPLE_RESULT" = success'
    sample_steps = {step["name"]: step for step in sample["steps"]}
    assert (
        'test "$EXPECTED_SHA" = "$GITHUB_SHA"'
        in sample_steps["Bind the checkout to the requested SHA"]["run"]
    )
    receipt_name = sample_steps["Upload Architecture evidence"]["with"]["name"]
    assert "github.run_id" in receipt_name and "github.run_attempt" in receipt_name
    verification = parity["steps"][-1]["run"]
    assert 'cmp - "pilot-evidence/$role/receipt.txt"' in verification
    assert "HEAD^{tree}" in verification
    assert 'test "${#receipts[@]}" -eq 3' in verification
    assert "architecture_pilot parity" in verification


def test_parity_command_has_no_external_path_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.engineering.ci.architecture_pilot import main

    monkeypatch.setattr(
        "sys.argv", ["architecture_pilot", "parity", "--parallel", "../outside.xml"]
    )
    with pytest.raises(SystemExit, match="2"):
        main()
