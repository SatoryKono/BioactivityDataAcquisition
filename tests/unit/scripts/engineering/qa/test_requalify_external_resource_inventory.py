"""Real Git source changes must be reviewed before the canonical writer can run."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

from scripts.engineering.qa import external_resource_inventory as inventory
from scripts.engineering.qa import requalify_external_resource_inventory as producer
from scripts.engineering.qa.__main__ import main as qa_main

pytestmark = pytest.mark.unit
SOURCE = "src/bioetl/fixture.py"
REVIEW = "configs/quality/requalification-review.json"
TEXT = "def read_file():\n    with open('fixture') as stream:\n        return stream.read()\n"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def commit_source(root: Path, content: str) -> str:
    (root / SOURCE).write_text(content, encoding="utf-8", newline="\n")
    git(root, "add", "--", SOURCE)
    git(root, "commit", "-qm", "fixture source")
    return git(root, "rev-parse", "HEAD")


@pytest.mark.parametrize("deleted", [False, True])
def test_exclusion_retirement_requires_deleted_source(
    candidate: tuple, deleted: bool
) -> None:
    root, review, _ = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    path = "src/bioetl/retired.py" if deleted else SOURCE
    ref = {"file": path, "line": 2, "expression": "open('fixture')"}
    payload = {"delegations_and_exclusions": [dict(ref)]}
    change = {"exclusion_moves": [{"from": ref, "to": None}]}

    if deleted:
        producer._apply_exclusion_moves(payload, change, snapshot)
        assert payload["delegations_and_exclusions"] == []
    else:
        with pytest.raises(ValueError, match="exact deleted source"):
            producer._apply_exclusion_moves(payload, change, snapshot)
        assert payload["delegations_and_exclusions"] == [ref]


def test_reviewed_anchor_move_keeps_the_binding_edge(candidate: tuple) -> None:
    root, review, _ = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    binding = {
        "binding_caller": "bioetl.fixture.read_file",
        "binding_symbol": "builtins.open",
        "binding_relation": "open",
    }
    refs = [{"file": SOURCE, "line": 2, "source_segment": "", **binding}]
    selector = {
        "file": SOURCE,
        "scope": "read_file",
        "segment": "with open('fixture') as stream:",
    }
    assert (
        producer._move_matching_references(
            refs, {"file": SOURCE, "line": 2}, selector, snapshot
        )
        == 1
    )
    assert refs[0]["source_segment"] == "with open('fixture') as stream:"
    assert refs[0]["line"] == 4
    assert {key: refs[0][key] for key in binding} == binding
    assert refs[0]["source_commit"] == review["source_ref"]


def test_anchor_move_cannot_silently_rebind_the_caller(candidate: tuple) -> None:
    root, review, _ = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    refs = [{"file": SOURCE, "line": 2, "binding_caller": "bioetl.fixture.other"}]
    selector = {
        "file": SOURCE,
        "scope": "read_file",
        "segment": "with open('fixture') as stream:",
    }
    with pytest.raises(ValueError, match="binding caller"):
        producer._move_matching_references(
            refs, {"file": SOURCE, "line": 2}, selector, snapshot
        )


@pytest.mark.parametrize("expression_valid", [True, False])
def test_reviewed_alias_scope_move_preserves_expression_and_owner(
    candidate: tuple, expression_valid: bool
) -> None:
    root, review, _ = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    identity = "filesystem"
    alias = {
        "file": SOURCE,
        "line": 2,
        "resource_identity": identity,
        "expression": "open('fixture')" if expression_valid else "open('other')",
        "reason": "delegated",
    }
    payload = {
        "operation_aliases": [dict(alias)],
        "resources": [{"identity": identity, "operation_aliases": [dict(alias)]}],
    }
    moves = {
        "operation_alias_moves": [
            {
                "identity": identity,
                "file": SOURCE,
                "line": 2,
                "target": {
                    "file": SOURCE,
                    "scope": "read_file",
                    "call": "open",
                    "line": 4,
                },
            }
        ],
    }
    if not expression_valid:
        original = deepcopy(payload)
        with pytest.raises(ValueError, match="one unchanged call"):
            producer._apply_operation_alias_moves(payload, moves, snapshot)
        assert payload == original
        return
    producer._apply_operation_alias_moves(payload, moves, snapshot)
    current = payload["operation_aliases"][0]
    assert current == payload["resources"][0]["operation_aliases"][0]
    assert current["line"] == 4
    assert current["source_commit"] == review["source_ref"]
    assert current["resource_identity"] == identity
    assert current["expression"] == "open('fixture')"


def test_batch_alias_moves_bind_to_original_lines(candidate: tuple) -> None:
    root, _, _ = candidate
    source_ref = commit_source(
        root,
        "# comments\n# comments\n\n"
        + TEXT
        + "\n\n\n"
        + TEXT.replace("read_file", "read_again"),
    )
    snapshot = producer._snapshot(root, source_ref)
    identity = "filesystem"
    aliases = [
        {
            "file": SOURCE,
            "line": line,
            "resource_identity": identity,
            "expression": "open('fixture')",
            "reason": "delegated",
        }
        for line in (2, 5)
    ]
    payload = {
        "operation_aliases": deepcopy(aliases),
        "resources": [{"identity": identity, "operation_aliases": deepcopy(aliases)}],
    }
    moves = {
        "operation_alias_moves": [
            {
                "identity": identity,
                "file": SOURCE,
                "line": old,
                "target": {"file": SOURCE, "scope": scope, "call": "open", "line": new},
            }
            for old, new, scope in ((2, 5, "read_file"), (5, 11, "read_again"))
        ],
    }
    producer._apply_operation_alias_moves(payload, moves, snapshot)
    assert payload["operation_aliases"] == payload["resources"][0]["operation_aliases"]
    assert [alias["line"] for alias in payload["operation_aliases"]] == [5, 11]


def test_shutdown_move_preserves_mixed_contract_and_refreshes_labels(
    candidate: tuple,
) -> None:
    root, review, _ = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    label = f"context exits at {SOURCE}:2"
    record = {
        "creation_sites": [
            {"file": SOURCE, "line": 4, "expression": "open('fixture')"}
        ],
        "cleanup_sources": [{"file": SOURCE, "line": 4, "cleanup_relation": label}],
        "closer": f"{label}; delegated close",
        "shutdown_by_site": [
            {"file": SOURCE, "line": 2, "closer": label, "contract": "context"},
            {
                "file": SOURCE,
                "line": 7,
                "closer": "delegated close",
                "contract": "delegate",
            },
        ],
    }
    moves = {
        "shutdown_site_moves": [
            {
                "identity": "filesystem",
                "old_line": 2,
                "target": {
                    "file": SOURCE,
                    "line": 4,
                    "scope": "read_file",
                    "call": "open",
                },
            }
        ]
    }
    producer._apply_reviewed_shutdown_moves({"filesystem": record}, moves, snapshot)
    context, delegated = record["shutdown_by_site"]
    assert (context["line"], context["contract"], context["closer"]) == (
        4,
        "context",
        f"context exits at {SOURCE}:4",
    )
    assert (delegated["line"], delegated["contract"]) == (7, "delegate")
    assert record["closer"] == f"context exits at {SOURCE}:4; delegated close"


@pytest.mark.parametrize(
    "case",
    ["valid", "wrong_contract", "wrong_site", "duplicate", "blank", "broad_selector"],
)
def test_shutdown_contract_update_requires_exact_old_contract_and_creation_site(
    candidate: tuple, case: str
) -> None:
    root, review, _ = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    record = {
        "creation_sites": [
            {"file": SOURCE, "line": 4, "expression": "open('fixture')"}
        ],
        "shutdown_by_site": [
            {
                "file": SOURCE,
                "line": 4,
                "closer": "close",
                "contract": "prior verified rule",
            },
            {"file": SOURCE, "line": 7, "closer": "delegate", "contract": "other rule"},
        ],
        "closer": "close; delegate",
    }
    update = {
        "identity": "filesystem",
        "target": {
            "file": SOURCE,
            "line": 4,
            "scope": "read_file",
            "call": "open",
            "expression": "open('fixture')",
        },
        "expected_contract": "prior verified rule",
        "contract": "reviewed current lexical closure",
    }
    invalid = deepcopy(update)
    if case == "wrong_contract":
        invalid["expected_contract"] = "stale rule"
    elif case == "wrong_site":
        invalid["target"]["line"] = 7
    elif case == "blank":
        invalid["contract"] = " "
    elif case == "broad_selector":
        invalid["target"].pop("expression")
    updates = [update] if case == "valid" else [update, invalid]
    reviewed = {**review, "shutdown_contract_updates": updates}
    producer._validate_review_schema(reviewed)
    before = deepcopy(record)
    if case == "valid":
        producer._apply_reviewed_shutdown_contract_updates(
            {"filesystem": record}, reviewed, snapshot
        )
        expected = deepcopy(before)
        expected["shutdown_by_site"][0]["contract"] = update["contract"]
        assert record == expected
    else:
        with pytest.raises(
            ValueError,
            match="reviewed acquisition|exact acquisition selector|unchanged prior contract",
        ):
            producer._apply_reviewed_shutdown_contract_updates(
                {"filesystem": record}, reviewed, snapshot
            )
        assert record == before


@pytest.mark.parametrize("order", ["forward", "reverse", "duplicate", "convergent"])
def test_batch_shutdown_moves_and_closer_labels_use_original_coordinates(
    candidate: tuple, order: str
) -> None:
    root, _, _ = candidate
    ref = commit_source(
        root,
        "# comment\n# comment\n\n"
        + TEXT
        + "\n\n\n"
        + TEXT.replace("read_file", "read_again"),
    )
    snapshot = producer._snapshot(root, ref)
    old_lines, new_lines = [2, 5], [5, 11]

    def label(line: int) -> str:
        return f"context exits at {SOURCE}:{line}"

    record = {
        "creation_sites": [
            {"file": SOURCE, "line": line, "expression": "open('fixture')"}
            for line in new_lines
        ],
        "cleanup_sources": [
            {"file": SOURCE, "line": new, "cleanup_relation": label(old)}
            for old, new in zip(old_lines, new_lines, strict=True)
        ],
        "closer": "; ".join(map(label, old_lines)),
        "shutdown_by_site": [
            {
                "file": SOURCE,
                "line": old,
                "closer": label(old),
                "contract": f"rule {old}",
            }
            for old in old_lines
        ],
    }
    moves = [
        {
            "identity": "filesystem",
            "old_line": old,
            "target": {"file": SOURCE, "line": new, "scope": scope, "call": "open"},
        }
        for old, new, scope in [(2, 5, "read_file"), (5, 11, "read_again")]
    ]
    if order in {"duplicate", "convergent"}:
        original = deepcopy(record)
        invalid = (
            [*moves, moves[0]]
            if order == "duplicate"
            else [moves[0], {**moves[1], "target": moves[0]["target"]}]
        )
        expected = "distinct rows" if order == "duplicate" else "distinct destinations"
        with pytest.raises(ValueError, match=expected):
            producer._apply_reviewed_shutdown_moves(
                {"filesystem": record},
                {"shutdown_site_moves": invalid},
                snapshot,
            )
        assert record == original
        return
    if order == "reverse":
        moves.reverse()
        record["cleanup_sources"].reverse()
    producer._apply_reviewed_shutdown_moves(
        {"filesystem": record}, {"shutdown_site_moves": moves}, snapshot
    )
    assert record["closer"] == "; ".join(map(label, new_lines))
    assert [
        (r["line"], r["closer"], r["contract"]) for r in record["shutdown_by_site"]
    ] == [
        (new, label(new), f"rule {old}")
        for old, new in zip(old_lines, new_lines, strict=True)
    ]


@pytest.fixture
def candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, dict, dict]:
    root = tmp_path / "repo"
    (root / SOURCE).parent.mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "core.autocrlf", "false")
    first = commit_source(root, TEXT)
    ref = {
        "file": SOURCE,
        "line": 2,
        "expression": "open('fixture')",
        "source_commit": first,
        "source_blob": git(root, "rev-parse", f"HEAD:{SOURCE}"),
        "content_sha256": hashlib.sha256(TEXT.encode()).hexdigest(),
    }
    record = {
        "identity": "fixture.file",
        "type": "file",
        "creator": ["read_file"],
        "owner": "read_file operation",
        "closer": "with exit",
        "lifetime": "one read",
        "shutdown_contract": "file context exits",
        "production_entrypoint": "fixture.read_file",
        "call_path": ["read_file", "open"],
        "creation_sites": [deepcopy(ref)],
        "shutdown_by_site": [
            {
                "file": SOURCE,
                "line": 2,
                "closer": "with exit",
                "contract": "file context exits",
            }
        ],
        "production_binding": [deepcopy(ref)],
        "qualification": "SOURCE_QUALIFIED_NOT_RUNTIME_VERIFIED",
        "scenarios": {
            name: {
                "applicability": "owning operation",
                "expected": "close stream",
                "observation": "observe actual stream",
                "runtime_result": "NOT_RUN_12553",
            }
            for name in inventory.SCENARIOS
        },
    }
    original = {
        "schema_version": 1,
        "source_commit": first,
        "source_tree": git(root, "rev-parse", "HEAD^{tree}"),
        "source_files": {SOURCE: ref["source_blob"]},
        "resources": [record],
        "accepted_site_keys": [[SOURCE, 2, "open('fixture')"]],
        "delegations_and_exclusions": [],
        "prior_candidates_input": {"count": 1},
        "prior_candidate_dispositions": [
            {
                "candidate_id": "old-1",
                "object": "file",
                "file": SOURCE,
                "disposition": "retained",
                "resource_definitions": ["fixture.file"],
            }
        ],
        "scope_statement": "fixture",
        "completeness_method": "independent AST census",
        "history_statement": "retain history",
        "reuse_statement": "reuse old source",
    }
    inventory.write_catalog(original, root)
    (root / inventory.REPORT).parent.mkdir(parents=True)
    (root / inventory.REPORT).write_text(
        inventory.render(original), encoding="utf-8", newline="\n"
    )
    git(
        root,
        "add",
        "--",
        inventory.CATALOG.as_posix(),
        "configs/quality/external_resource_inventory/part-01.json",
        inventory.REPORT.as_posix(),
    )
    git(root, "commit", "-qm", "fixture catalog")
    base = git(root, "rev-parse", "HEAD")
    target = commit_source(root, "\n\n" + TEXT)
    review = {
        "schema_version": 1,
        "catalog_ref": base,
        "source_ref": target,
        "source_reviews": {
            SOURCE: "Only source location changed; context ownership unchanged."
        },
    }
    monkeypatch.setattr(inventory, "ROOT", root)
    return root, review, original


def invoke(root: Path, review: dict, mode: str) -> int:
    (root / REVIEW).write_text(json.dumps(review), encoding="utf-8")
    return qa_main(["requalify-external-resource-inventory", "--review", REVIEW, mode])


def outputs(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in [
            root / inventory.CATALOG,
            root / inventory.REPORT,
            *sorted((root / inventory.CATALOG.with_suffix("")).glob("part-*.json")),
        ]
    }


def test_check_update_check_is_readonly_idempotent_and_preserves_history(
    candidate: tuple,
) -> None:
    root, review, original = candidate
    before = outputs(root)
    assert invoke(root, review, "--check") == 1
    assert outputs(root) == before
    assert invoke(root, review, "--update") == 0
    after = outputs(root)
    assert invoke(root, review, "--check") == 0
    assert invoke(root, review, "--update") == 0
    assert outputs(root) == after
    current = inventory.load_catalog(root)
    assert current["resources"][0]["shutdown_by_site"] == [
        {
            "file": SOURCE,
            "line": 4,
            "closer": "with exit",
            "contract": "file context exits",
        }
    ]
    assert (
        current["prior_candidate_dispositions"]
        == original["prior_candidate_dispositions"]
    )
    assert current["resources"][0]["creation_sites"][0]["line"] == 4
    assert current["source_commit"] == review["source_ref"]
    assert current["source_requalification"]["runtime_result"] == "NOT_RUN_12553"


def test_requalification_preserves_baseline_across_runs(candidate: tuple) -> None:
    root, review, original = candidate
    assert invoke(root, review, "--update") == 0
    git(root, "add", "-u")
    git(root, "commit", "-qm", "first qualification")
    review["catalog_ref"] = git(root, "rev-parse", "HEAD")
    review["source_reviews"] = {}
    assert invoke(root, review, "--update") == 0
    current = inventory.load_catalog(root)
    assert (
        current["source_requalification"]["baseline_source_ref"]
        == original["source_commit"]
    )
    assert original["source_commit"] in (root / inventory.REPORT).read_text()
    assert invoke(root, review, "--check") == 0


def test_additional_site_accepts_empty_legacy_shutdown_map(candidate: tuple) -> None:
    root, review, original = candidate
    snapshot = producer._snapshot(root, review["source_ref"])
    payload = deepcopy(original)
    payload["resources"][0]["shutdown_by_site"] = {}
    decisions = {
        "additional_sites": {
            "fixture.file": [
                {
                    "site": {"file": SOURCE, "scope": "read_file", "call": "open"},
                    "shutdown": "file context exits",
                }
            ]
        }
    }
    producer._add_reviewed_creation_sites(payload, decisions, snapshot)
    assert payload["resources"][0]["shutdown_by_site"] == [
        {
            "file": SOURCE,
            "line": 4,
            "closer": "with exit",
            "contract": "file context exits",
        }
    ]


def test_reviewed_reference_move_can_cross_source_files(candidate: tuple) -> None:
    root, review, _ = candidate
    moved = "src/bioetl/moved_fixture.py"
    (root / SOURCE).write_text(
        "def read_file():\n    return None\n", encoding="utf-8", newline="\n"
    )
    (root / moved).write_text(TEXT, encoding="utf-8", newline="\n")
    git(root, "add", "--", SOURCE, moved)
    git(root, "commit", "-qm", "move fixture acquisition")
    review["source_ref"] = git(root, "rev-parse", "HEAD")
    review["source_reviews"][SOURCE] = (
        "The reviewed file read moved to its owning module."
    )
    review["source_reviews"][moved] = (
        "The existing file read retains the same lifetime."
    )
    review["reference_moves"] = [
        {
            "identity": "fixture.file",
            "fields": ["creation_sites", "production_binding"],
            "from": {
                "file": SOURCE,
                "line": 2,
                "expression": "open('fixture')",
            },
            "to": {"file": moved, "scope": "read_file", "call": "open"},
        }
    ]

    assert invoke(root, review, "--update") == 0
    current = inventory.load_catalog(root)
    resource = current["resources"][0]
    assert resource["creation_sites"][0]["file"] == moved
    assert resource["production_binding"][0]["file"] == moved


def test_public_review_selects_duplicate_call_by_exact_line(candidate: tuple) -> None:
    root, review, _ = candidate
    review["source_ref"] = commit_source(
        root,
        "\n\n"
        + TEXT
        + "\ndef other(outcome):\n    outcome.read_bytes()\n    outcome.read_bytes()\n",
    )
    selector = {
        "file": SOURCE,
        "scope": "other",
        "call": "outcome.read_bytes",
        "expression": "outcome.read_bytes()",
    }
    review["new_exclusions"] = [{**selector, "reason": "reviewed read"}]
    before = outputs(root)
    assert invoke(root, review, "--update") == 1
    assert outputs(root) == before
    for change in (
        {"line": 7},
        {"line": 8, "scope": "read_file"},
        {"line": 8, "call": "other"},
        {"line": 8, "expression": "outcome.read_bytes(1)"},
        {"line": True},
    ):
        review["new_exclusions"] = [{**selector, **change, "reason": "reviewed read"}]
        assert invoke(root, review, "--update") == 1
        assert outputs(root) == before
    review["new_exclusions"] = [
        {**selector, "line": line, "reason": "reviewed read"} for line in (8, 9)
    ]
    assert invoke(root, review, "--update") == 0
    current = inventory.load_catalog(root)
    assert [row["line"] for row in current["delegations_and_exclusions"]] == [8, 9]
    assert invoke(root, review, "--check") == 0


def test_real_squash_preserves_source_review_without_qualifying_dirty_inputs(
    candidate: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.engineering.ci import test_telemetry_provenance as provenance

    root, review, _ = candidate
    assert invoke(root, review, "--update") == 0
    git(root, "add", "--", *outputs(root), REVIEW)
    git(root, "commit", "-qm", "reviewed candidate")
    published = git(root, "rev-parse", "HEAD")
    tree = git(root, "rev-parse", "HEAD^{tree}")
    merge = git(
        root, "commit-tree", tree, "-p", review["catalog_ref"], "-m", "squash fixture"
    )
    git(root, "checkout", "--detach", merge)
    pr = {
        "number": 42,
        "merged": True,
        "base": {"repo": {"full_name": provenance.REPOSITORY}},
        "head": {"sha": published},
        "merge_commit_sha": merge,
    }
    receipt = root / provenance.PUBLICATION_RECEIPT
    receipt.parent.mkdir(parents=True)
    receipt.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "verification_mode": "live_github",
                "reviewed_source_commits": [
                    review["source_ref"],
                    review["catalog_ref"],
                ],
                "retrieved_from": f"https://api.github.com/repos/{provenance.REPOSITORY}/pulls/42",
                "github_pull_request": pr,
            }
        )
    )
    monkeypatch.setattr(provenance, "_read_github_json", lambda _: deepcopy(pr))
    before = outputs(root)
    assert invoke(root, review, "--check") == 0
    assert outputs(root) == before
    (root / SOURCE).write_text("\n\n\n" + TEXT, encoding="utf-8")
    assert invoke(root, review, "--check") == 1
    assert outputs(root) == before


@pytest.mark.parametrize(
    "fault",
    [
        "missing-review",
        "extra-review",
        "identity-update",
        "runtime-pass",
        "unknown-field",
        "symbolic-ref",
        "dirty-source",
        "extra-tracked-source",
        "unreviewed-acquisition",
        "ambiguous-reference",
    ],
)
def test_invalid_delta_never_changes_outputs(candidate: tuple, fault: str) -> None:
    root, review, original = candidate
    if fault == "missing-review":
        review["source_reviews"] = {}
    elif fault == "extra-review":
        review["source_reviews"]["src/bioetl/extra.py"] = "not part of this revision"
    elif fault == "identity-update":
        review["resource_updates"] = {"fixture.file": {"identity": "replacement"}}
    elif fault == "runtime-pass":
        scenarios = deepcopy(original["resources"][0]["scenarios"])
        scenarios["normal"]["runtime_result"] = "PASS"
        review["resource_updates"] = {"fixture.file": {"scenarios": scenarios}}
    elif fault == "unknown-field":
        review["prior_candidate_dispositions"] = []
    elif fault == "symbolic-ref":
        review["source_ref"] = "HEAD"
    elif fault == "dirty-source":
        (root / SOURCE).write_text("\n\n\n" + TEXT, encoding="utf-8")
    elif fault == "extra-tracked-source":
        (root / "src/bioetl/extra.py").write_text(
            "open('unreviewed')\n", encoding="utf-8"
        )
        git(root, "add", "--", "src/bioetl/extra.py")
    elif fault == "unreviewed-acquisition":
        review["source_ref"] = commit_source(
            root, "\n\n" + TEXT + "\nopen('unreviewed')\n"
        )
    else:
        review["source_ref"] = commit_source(
            root, "def read_file():\n    open('fixture')\n    open('fixture')\n"
        )
    before = outputs(root)
    assert invoke(root, review, "--update") == 1
    assert outputs(root) == before


def test_new_resource_must_cover_the_actual_new_acquisition(candidate: tuple) -> None:
    root, review, original = candidate
    review["source_ref"] = commit_source(
        root,
        "\n\n"
        + TEXT
        + "\ndef read_second():\n    with open('second') as stream:\n        return stream.read()\n",
    )
    resource = deepcopy(original["resources"][0])
    for field in ("creation_sites", "production_binding"):
        resource.pop(field)
    resource.update(
        identity="fixture.second",
        creator=["read_second"],
        site_selectors=[
            {
                "file": SOURCE,
                "scope": "read_second",
                "call": "open",
                "expression": "open('second')",
            }
        ],
    )
    review["new_resources"] = [resource]
    assert invoke(root, review, "--update") == 0
    current = inventory.load_catalog(root)
    assert {r["identity"] for r in current["resources"]} == {
        "fixture.file",
        "fixture.second",
    }
    assert len(current["accepted_site_keys"]) == 2
    assert invoke(root, review, "--check") == 0


def test_review_path_cannot_escape_quality_inputs(candidate: tuple) -> None:
    root, review, _ = candidate
    outside = root.parent / "outside.json"
    outside.write_text(json.dumps(review), encoding="utf-8")
    before = outputs(root)
    assert producer.main(["--review", str(outside), "--update"]) == 1
    assert outputs(root) == before


def test_native_validator_rejects_forged_review_counts(candidate: tuple) -> None:
    root, review, _ = candidate
    assert invoke(root, review, "--update") == 0
    payload = inventory.load_catalog(root)
    payload["source_requalification"]["definition_count"] += 1
    snapshot = producer._snapshot(root, review["source_ref"])
    errors = inventory.validate_inventory(payload, snapshot.sources, snapshot.blobs)
    assert any(
        "source review identity/counts/runtime claim" in error for error in errors
    )
