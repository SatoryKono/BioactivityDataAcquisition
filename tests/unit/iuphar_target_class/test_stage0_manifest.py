"""TC-01 stage-0 manifest: unestablished fields stay restricted."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pandas as pd
import pandera.pandas as pa
import pytest

from iuphar_target_class.stage0.build import build_artifacts, publish_stage0
from iuphar_target_class.stage0.__main__ import main as stage0_main
from iuphar_target_class.stage0.constants import (
    PROVENANCE_ESTABLISHED,
    PROVENANCE_UNESTABLISHED,
    USAGE_CANDIDATE_ONLY,
    USAGE_LEGACY,
)
from iuphar_target_class.stage0.io import atomic_write_bytes, sha256_bytes, sha256_file
from iuphar_target_class.stage0.survey import survey_from_object

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[3]
SURVEY_PATH = REPO / "data" / "iuphar_target_class" / "stage0" / "survey.json"
OUTPUT_DIR = SURVEY_PATH.parent
ARTIFACTS = (
    "content_checks.csv",
    "m_code_versions.csv",
    "manifest.json",
    "provenance_map.csv",
    "stage_report.json",
)


def _base_survey(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "candidate_files": [],
        "expected_materials": [],
        "gold_standard_reviewer": None,
        "gold_standard_reviewer_source": None,
        "issued_on": "2026-11-10",
        "local_observations": [],
        "m_code_versions": [],
        "module_executor": None,
        "module_executor_source": None,
        "plan_revision": "8",
        "plan_version": "1",
        "provenance_claims": [
            {
                "confirmation_owner": None,
                "field_id": field_id,
                "rule_or_process": None,
                "source_ref": None,
                "source_sha256": None,
            }
            for field_id in ("L1", "L2", "g2p_availability", "target_all")
        ],
        "recorded_at_utc": "2026-11-11T18:45:00Z",
        "result_owner_name": "Федор Новиков",
        "result_owner_source": "план v1 r8 §1.1",
    }
    payload.update(overrides)
    return payload


def _claim(field_id: str, **overrides: object) -> dict[str, object]:
    claim: dict[str, object] = {
        "confirmation_owner": None,
        "field_id": field_id,
        "rule_or_process": None,
        "source_ref": None,
        "source_sha256": None,
    }
    claim.update(overrides)
    return claim


def _publish(repo: Path, survey: dict[str, object], output: Path) -> dict[str, bytes]:
    survey_path = repo / "survey.json"
    encoded = (
        json.dumps(survey, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode(
        "utf-8",
    )
    survey_path.write_bytes(encoded)
    loaded = survey_from_object(json.loads(encoded.decode("utf-8")))
    return build_artifacts(
        repo_root=repo,
        survey=loaded,
        survey_sha256=sha256_bytes(encoded),
        output_dir=output,
    )


def test_committed_bundle_matches_rebuild() -> None:
    survey_bytes = SURVEY_PATH.read_bytes()
    survey = survey_from_object(json.loads(survey_bytes.decode("utf-8")))
    rebuilt = build_artifacts(
        repo_root=REPO,
        survey=survey,
        survey_sha256=sha256_bytes(survey_bytes),
        output_dir=OUTPUT_DIR,
    )
    for name in ARTIFACTS:
        assert (OUTPUT_DIR / name).read_bytes() == rebuilt[name]


def test_committed_manifest_pins_hashes_and_blocks_ground_truth() -> None:
    manifest = json.loads((OUTPUT_DIR / "manifest.json").read_text(encoding="utf-8"))
    report = json.loads((OUTPUT_DIR / "stage_report.json").read_text(encoding="utf-8"))
    provenance = (OUTPUT_DIR / "provenance_map.csv").read_text(encoding="utf-8")
    assert manifest["biological_accuracy_accepted"] is False
    assert manifest["development_mode"] == "synthetic_fixtures_only"
    assert manifest["copies"] == []
    assert manifest["m_code_version_status"] == PROVENANCE_UNESTABLISHED
    assert manifest["missing_parameters"] == []
    assert manifest["roles"]["result_owner"]["name"] == "Федор Новиков"
    assert manifest["roles"]["result_owner"]["status"] == "назначен"
    assert manifest["roles"]["module_executor"]["name"] == "Cursor"
    assert manifest["roles"]["module_executor"]["status"] == "назначен"
    assert manifest["roles"]["gold_standard_reviewer"]["name"] == "Cursor"
    assert manifest["roles"]["gold_standard_reviewer"]["status"] == "назначен"
    for name, digest in manifest["artifact_sha256"].items():
        payload = (OUTPUT_DIR / name).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == digest
    assert report["statement"].startswith("Без проверенных данных")
    assert report["stage_status"] == "recorded_without_biological_acceptance"
    assert all(item["status"] != "PASS" for item in report["criteria"])
    assert all(not line.endswith(",true") for line in provenance.splitlines()[1:])
    content = (OUTPUT_DIR / "content_checks.csv").read_text(encoding="utf-8")
    assert "candidate:data/input/target.csv" in content
    assert "selected_copy" not in content
    assert (OUTPUT_DIR / "m_code_versions.csv").read_text(encoding="utf-8") == (
        "version_id,source_ref,source_sha256\n"
    )


def test_unestablished_limits_are_legacy_and_candidate_only() -> None:
    provenance = (
        (OUTPUT_DIR / "provenance_map.csv").read_text(encoding="utf-8").splitlines()
    )
    rows = {line.split(",")[0]: line for line in provenance[1:]}
    assert rows["target_all"].split(",")[1] == PROVENANCE_UNESTABLISHED
    assert rows["target_all"].split(",")[6] == USAGE_LEGACY
    assert rows["L1"].split(",")[6] == USAGE_CANDIDATE_ONLY
    assert rows["L2"].split(",")[6] == USAGE_CANDIDATE_ONLY
    assert rows["g2p_availability"].split(",")[1] == PROVENANCE_UNESTABLISHED
    assert rows["g2p_availability"].split(",")[6] == ""


def test_placeholder_role_is_rejected() -> None:
    payload = _base_survey(module_executor="[...]")
    with pytest.raises(ValueError, match="refusing to invent"):
        survey_from_object(payload)


@pytest.mark.parametrize("role", ["module_executor", "gold_standard_reviewer"])
@pytest.mark.parametrize("provided", ["name", "source"])
def test_role_requires_both_name_and_assignment_source(
    role: str, provided: str
) -> None:
    field = role if provided == "name" else f"{role}_source"
    with pytest.raises(ValueError, match="assignment source"):
        survey_from_object(_base_survey(**{field: "Cursor"}))


@pytest.mark.parametrize("source_exists", [False, True])
def test_m_code_version_rejects_unverified_hash(
    tmp_path: Path, source_exists: bool
) -> None:
    source = tmp_path / "processing.m"
    if source_exists:
        source.write_bytes(b"let result = 1 in result\n")
    payload = _base_survey(
        m_code_versions=[
            {
                "version_id": "v1",
                "source_ref": "processing.m",
                "source_sha256": "0" * 64,
            }
        ]
    )
    with pytest.raises(ValueError, match="M-code source"):
        _publish(tmp_path, payload, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_m_code_version_requires_actual_source_bytes(tmp_path: Path) -> None:
    source = tmp_path / "processing.m"
    original = b"let result = 1 in result\n"
    source.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()
    artifacts = _publish(
        tmp_path,
        _base_survey(
            m_code_versions=[
                {
                    "version_id": "v1",
                    "source_ref": "processing.m",
                    "source_sha256": digest,
                }
            ]
        ),
        tmp_path / "out",
    )
    assert (
        json.loads(artifacts["manifest.json"])["m_code_version_status"]
        == PROVENANCE_ESTABLISHED
    )
    assert digest.encode() in artifacts["m_code_versions.csv"]
    assert source.read_bytes() == original


def test_partial_claim_is_not_ground_truth(tmp_path: Path) -> None:
    payload = _base_survey()
    claims = payload["provenance_claims"]
    assert isinstance(claims, list)
    claims[3] = _claim("target_all", source_ref="data/input/target.csv")
    artifacts = _publish(tmp_path, payload, tmp_path / "out")
    text = artifacts["provenance_map.csv"].decode("utf-8")
    target_row = next(
        line for line in text.splitlines() if line.startswith("target_all,")
    )
    assert PROVENANCE_UNESTABLISHED in target_row
    assert target_row.endswith(",legacy,false")
    assert b"true" not in artifacts["provenance_map.csv"]


def test_established_claim_requires_copy_and_all_three_elements(tmp_path: Path) -> None:
    source = tmp_path / "tables" / "target_all.csv"
    source.parent.mkdir(parents=True)
    source.write_text("target_all\nEnzyme\n", encoding="utf-8", newline="\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    before = source.read_bytes()
    payload = _base_survey(
        candidate_files=[
            {"relative_path": "tables/target_all.csv", "select_as_source": True}
        ],
    )
    claims = payload["provenance_claims"]
    assert isinstance(claims, list)
    claims[3] = _claim(
        "target_all",
        source_ref="tables/target_all.csv",
        source_sha256=digest,
        rule_or_process="копия выгрузки, правило зафиксировано в сопроводительной записи",
        confirmation_owner="проверяющий эталонов",
    )
    output = tmp_path / "out"
    artifacts = _publish(tmp_path, payload, output)
    assert source.read_bytes() == before
    copy_path = output / "copies" / f"{digest}.bin"
    assert copy_path.read_bytes() == before
    text = artifacts["provenance_map.csv"].decode("utf-8")
    target_row = next(
        line for line in text.splitlines() if line.startswith("target_all,")
    )
    assert PROVENANCE_ESTABLISHED in target_row
    assert target_row.endswith(",,true")
    report = json.loads(artifacts["stage_report.json"].decode("utf-8"))
    assert report["biological_accuracy_accepted"] is False
    assert report["stage_status"] == "incomplete_missing_parameters"


def test_hash_mismatch_stays_unestablished(tmp_path: Path) -> None:
    source = tmp_path / "tables" / "target_all.csv"
    source.parent.mkdir(parents=True)
    source.write_text("target_all\nEnzyme\n", encoding="utf-8", newline="\n")
    payload = _base_survey(
        candidate_files=[
            {"relative_path": "tables/target_all.csv", "select_as_source": True}
        ],
    )
    claims = payload["provenance_claims"]
    assert isinstance(claims, list)
    claims[3] = _claim(
        "target_all",
        source_ref="tables/target_all.csv",
        source_sha256="0" * 64,
        rule_or_process="правило",
        confirmation_owner="проверяющий",
    )
    artifacts = _publish(tmp_path, payload, tmp_path / "out")
    text = artifacts["provenance_map.csv"].decode("utf-8")
    target_row = next(
        line for line in text.splitlines() if line.startswith("target_all,")
    )
    assert PROVENANCE_UNESTABLISHED in target_row
    assert target_row.endswith(",legacy,false")


def test_republish_is_byte_identical(tmp_path: Path) -> None:
    payload = _base_survey()
    first = _publish(tmp_path, payload, tmp_path / "a")
    second = _publish(tmp_path, payload, tmp_path / "b")
    assert first == second


def test_atomic_write_replaces_and_removes_temp(tmp_path: Path) -> None:
    target = tmp_path / "manifest.json"
    atomic_write_bytes(target, b"one\n", root=tmp_path)
    atomic_write_bytes(target, b"two\n", root=tmp_path)
    assert target.read_bytes() == b"two\n"
    assert not (tmp_path / ".manifest.json.tmp").exists()
    assert not list(tmp_path.glob(".manifest.json.*.tmp"))


def test_atomic_write_preserves_existing_temp_sibling(tmp_path: Path) -> None:
    target = tmp_path / "manifest.json"
    sibling = tmp_path / ".manifest.json.tmp"
    sibling.write_bytes(b"original source bytes\n")
    atomic_write_bytes(target, b"published\n", root=tmp_path)
    assert sibling.read_bytes() == b"original source bytes\n"
    assert target.read_bytes() == b"published\n"
    assert set(tmp_path.iterdir()) == {target, sibling}


def test_atomic_write_cleans_own_temp_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "manifest.json"
    target.write_bytes(b"previous publication\n")

    def fail_replace(_source: Path, _destination: Path) -> None:
        raise OSError("replacement unavailable")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="replacement unavailable"):
        atomic_write_bytes(target, b"new publication\n", root=tmp_path)
    assert target.read_bytes() == b"previous publication\n"
    assert set(tmp_path.iterdir()) == {target}


def test_schema_rejects_unestablished_ground_truth(tmp_path: Path) -> None:
    from iuphar_target_class.stage0.schema import ProvenanceMapSchema

    artifacts = _publish(tmp_path, _base_survey(), tmp_path / "out")
    frame = pd.read_csv(
        io.BytesIO(artifacts["provenance_map.csv"]), keep_default_na=False
    )
    frame["accepted_as_ground_truth"] = frame["accepted_as_ground_truth"].map(
        {"true": True, "false": False},
    )
    frame.loc[frame["field_id"].eq("target_all"), "accepted_as_ground_truth"] = True
    for column in (
        "source_ref",
        "source_sha256",
        "rule_or_process",
        "confirmation_owner",
    ):
        frame[column] = frame[column].replace({"": pd.NA})
    with pytest.raises(pa.errors.SchemaError):
        ProvenanceMapSchema.validate(frame)


def test_publish_stage0_writes_the_committed_names(tmp_path: Path) -> None:
    survey_path = tmp_path / "survey.json"
    survey_path.write_text(
        json.dumps(_base_survey(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    output = tmp_path / "stage0"
    publish_stage0(tmp_path, survey_path, output)
    for name in ARTIFACTS:
        assert (output / name).is_file()


def test_utf8_bom_does_not_hide_watched_header(tmp_path: Path) -> None:
    source = tmp_path / "tables" / "target_all.csv"
    source.parent.mkdir(parents=True)
    source.write_bytes("target_all\nEnzyme\n".encode("utf-8-sig"))
    raw = source.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    payload = _base_survey(
        candidate_files=[
            {"relative_path": "tables/target_all.csv", "select_as_source": False},
        ],
    )
    artifacts = _publish(tmp_path, payload, tmp_path / "out")
    text = artifacts["content_checks.csv"].decode("utf-8")
    row = next(line for line in text.splitlines() if "tables/target_all.csv" in line)
    assert ",target_all," in row
    assert hashlib.sha256(raw).hexdigest() in row


def test_publish_rejects_output_outside_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    survey_path = repo / "survey.json"
    survey_path.write_text(
        json.dumps(_base_survey(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    with pytest.raises(ValueError, match="escapes repo"):
        publish_stage0(repo, survey_path, tmp_path / "outside")


def test_sha256_file_accepts_paths_outside_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    inside = root / "inside.txt"
    inside.write_text("inside", encoding="utf-8")
    monkeypatch.chdir(root)
    assert sha256_file(Path("inside.txt")) == hashlib.sha256(b"inside").hexdigest()
    assert sha256_file(outside) == hashlib.sha256(b"outside").hexdigest()


def test_cli_rejects_repo_root_outside_cwd(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as error:
        stage0_main(
            [
                "--repo-root",
                str(tmp_path.parent),
                "--survey",
                "survey.json",
                "--output-dir",
                "out",
            ]
        )
    assert error.value.code == 2


def test_publish_rejects_selected_symlink_outside_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.csv"
    outside.write_text("target_all\nsecret\n", encoding="utf-8")
    (repo / "link.csv").symlink_to(outside)
    survey_path = repo / "survey.json"
    survey_path.write_text(
        json.dumps(
            _base_survey(
                candidate_files=[
                    {"relative_path": "link.csv", "select_as_source": True},
                ]
            )
        ),
        encoding="utf-8",
    )

    def unexpected_hash(path: Path, *, root: Path | None = None) -> str:
        raise AssertionError(f"hash called before path validation: {path}")

    monkeypatch.setattr("iuphar_target_class.stage0.build.sha256_file", unexpected_hash)
    with pytest.raises(ValueError, match="path escapes repo"):
        publish_stage0(repo, survey_path, repo / "out")


@pytest.mark.skipif(
    sys.platform != "linux", reason="confined hashing requires Linux procfs"
)
def test_confined_hash_checks_opened_file(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    with pytest.raises(ValueError, match="outside allowed root"):
        sha256_file(outside, root=root)


@pytest.mark.skipif(
    sys.platform != "linux", reason="confined hashing requires Linux procfs"
)
def test_confined_hash_reads_opened_file_after_path_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    source = tmp_path / "source.txt"
    source.write_bytes(b"original")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_bytes(b"outside")
    original_open = os.open

    def replace_after_open(
        path: object, flags: int, *, dir_fd: int | None = None
    ) -> int:
        fd = original_open(path, flags, dir_fd=dir_fd)
        if dir_fd is not None:
            source.unlink()
            source.symlink_to(outside)
        return fd

    monkeypatch.setattr(os, "supports_dir_fd", {replace_after_open})
    monkeypatch.setattr(os, "open", replace_after_open)
    assert sha256_file(source, root=tmp_path) == hashlib.sha256(b"original").hexdigest()


@pytest.mark.skipif(
    sys.platform != "linux", reason="confined hashing requires Linux procfs"
)
def test_confined_hash_uses_pinned_root_after_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    root = tmp_path / "root"
    root.mkdir()
    (root / "source.txt").write_bytes(b"original")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "source.txt").write_bytes(b"outside")
    original_open = os.open

    def replace_root(path: object, flags: int, *, dir_fd: int | None = None) -> int:
        fd = original_open(path, flags, dir_fd=dir_fd)
        if dir_fd is None:
            root.rename(tmp_path / "original-root")
            root.symlink_to(outside, target_is_directory=True)
        return fd

    monkeypatch.setattr(os, "supports_dir_fd", {replace_root})
    monkeypatch.setattr(os, "open", replace_root)
    assert (
        sha256_file(root / "source.txt", root=root)
        == hashlib.sha256(b"original").hexdigest()
    )


@pytest.mark.skipif(
    sys.platform != "linux", reason="confined hashing requires Linux procfs"
)
def test_confined_hash_fails_closed_without_descriptor_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"data")

    def unavailable(path: object) -> str:
        raise OSError("unavailable")

    monkeypatch.setattr(Path, "readlink", unavailable)
    with pytest.raises(OSError, match="requires a final file descriptor path"):
        sha256_file(source, root=tmp_path)


def test_publish_rejects_output_that_replaces_a_source(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    tables = repo / "tables"
    tables.mkdir(parents=True)
    source = tables / "content_checks.csv"
    original = b"target_all\nEnzyme\n"
    source.write_bytes(original)
    survey_path = repo / "survey.json"
    survey_path.write_text(
        json.dumps(
            _base_survey(
                candidate_files=[
                    {
                        "relative_path": "tables/content_checks.csv",
                        "select_as_source": True,
                    },
                ],
            ),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    with pytest.raises(ValueError, match="replaces source"):
        publish_stage0(repo, survey_path, tables)
    assert source.read_bytes() == original
    assert not (tables / "manifest.json").exists()


@pytest.mark.parametrize("case", ["traversal", "symlink"])
def test_unconfined_hash_rejects_path_escape_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    import os

    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"outside")
    if case == "traversal":
        selected = root / ".." / "outside.txt"
    else:
        selected = root / "linked.txt"
        try:
            selected.symlink_to(outside)
        except OSError as error:
            pytest.skip(f"symlinks unavailable: {error}")

    def unexpected_open(*args: object, **kwargs: object) -> int:
        raise AssertionError("rejected input must not be opened")

    monkeypatch.setattr(os, "open", unexpected_open)
    with pytest.raises(ValueError, match="path traversal|outside selected parent"):
        sha256_file(selected)


@pytest.mark.parametrize("replace_ancestor", [False, True])
def test_confined_hash_rejects_root_replacement_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace_ancestor: bool
) -> None:
    import os

    parent = tmp_path / "parent"
    root = parent / "root"
    root.mkdir(parents=True)
    (root / "source.txt").write_bytes(b"original")
    outside = tmp_path / "outside"
    (outside / "root").mkdir(parents=True)
    (outside / "root" / "source.txt").write_bytes(b"outside")
    original_open = os.open

    def replace_before_open(
        path: object, flags: int, *, dir_fd: int | None = None
    ) -> int:
        if dir_fd is not None:
            raise AssertionError("file must not be opened through a replaced root")
        if replace_ancestor:
            parent.rename(tmp_path / "original-parent")
            parent.symlink_to(outside, target_is_directory=True)
        else:
            root.rename(tmp_path / "original-root")
            root.symlink_to(outside / "root", target_is_directory=True)
        return original_open(path, flags, dir_fd=dir_fd)

    monkeypatch.setattr(os, "supports_dir_fd", {replace_before_open})
    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises((OSError, ValueError)):
        sha256_file(root / "source.txt", root=root)
