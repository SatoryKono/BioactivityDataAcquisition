from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from scripts.ai.codex import local_state_audit

pytestmark = pytest.mark.unit


def _seed_home(tmp_path: Path) -> Path:
    home = tmp_path / ".codex"
    rules = home / "rules"
    sessions = home / "sessions"
    rules.mkdir(parents=True)
    sessions.mkdir()
    os.chmod(home, 0o755)
    os.chmod(rules, 0o755)
    os.chmod(sessions, 0o755)
    rule_file = rules / "default.rules"
    rule_file.write_text(
        "# sample\n"
        'prefix_rule(pattern=["git", "status"], decision="allow")\n'
        'prefix_rule(pattern=["bash", "-lc"], decision="allow")\n'
        'prefix_rule(pattern=["curl", "api_key=fake-test-value"], decision="allow")\n',
        encoding="utf-8",
    )
    os.chmod(rule_file, 0o644)
    session = sessions / "rollout-00000000-0000-0000-0000-000000000001.jsonl"
    session.write_text('{"sample": true}\n', encoding="utf-8")
    os.chmod(session, 0o644)
    return home


def test_audit_reports_aggregate_categories_without_sensitive_content(
    tmp_path: Path,
) -> None:
    home = _seed_home(tmp_path)
    profile = home / "balanced.config.toml"
    profile.write_text('model = "fixture"\n', encoding="utf-8")
    os.chmod(profile, 0o644)

    report = local_state_audit.collect_audit(home, retention_days=90)
    rendered = json.dumps(report)

    assert report["rules"]["rules"] == 3
    assert report["rules"]["dispositions"]["KEEP"] == 1
    assert report["rules"]["dispositions"]["REMOVE"] == 1
    assert report["rules"]["dispositions"]["SECRET_REVIEW"] == 1
    if os.name == "nt":
        assert report["permissions"]["mode_observation"] == "not_posix"
        assert report["permissions"]["unsafe_files"] == 0
        assert report["permissions"]["unsafe_directories"] == 0
    else:
        assert report["permissions"]["mode_observation"] == "posix"
        assert report["permissions"]["unsafe_files"] >= 3
    assert "fake-test-value" not in rendered
    assert "default.rules" not in rendered
    assert report["privacy"] == {
        "rule_content_emitted": False,
        "session_content_read": False,
        "credentials_emitted": False,
        "user_paths_emitted": False,
        "env_files_touched": False,
    }


def test_remediation_backup_and_restore_on_non_sensitive_sample(
    tmp_path: Path,
) -> None:
    home = _seed_home(tmp_path)
    original = (home / "rules/default.rules").read_text(encoding="utf-8")
    backup = home / "backups/codex-opt-sample"

    result = local_state_audit.apply_remediation(home, backup)

    assert result["backup"]["verified"] is True
    assert result["rules"]["before"] == 3
    assert result["rules"]["after"] == 1
    if os.name != "nt":
        assert result["permissions"]["unsafe_after"] == 0
        assert stat.S_IMODE(home.stat().st_mode) == 0o700
        assert stat.S_IMODE((home / "sessions").stat().st_mode) == 0o700
        assert (
            stat.S_IMODE((home / "sessions").iterdir().__next__().stat().st_mode)
            == 0o600
        )

    restored = local_state_audit.restore_backup(home, backup)

    assert restored["checksums_verified"] is True
    assert (home / "rules/default.rules").read_text(encoding="utf-8") == original
    if os.name != "nt":
        assert stat.S_IMODE(home.stat().st_mode) == 0o755
        assert stat.S_IMODE((home / "rules/default.rules").stat().st_mode) == 0o644


def test_unobservable_posix_modes_do_not_fail_an_otherwise_clean_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / ".codex"
    (home / "rules").mkdir(parents=True)
    rule = home / "rules" / "default.rules"
    rule.write_text(
        'prefix_rule(pattern=["git", "status"], decision="allow")\n',
        encoding="utf-8",
    )
    os.chmod(home, 0o755)
    os.chmod(rule, 0o644)
    monkeypatch.setattr(local_state_audit, "_mode_observation", lambda: "not_posix")

    report = local_state_audit.collect_audit(home, retention_days=90)

    assert report["permissions"]["unsafe_files"] == 0
    assert report["permissions"]["unsafe_directories"] == 0
    assert report["status"] == "WARN"


def test_retention_inventory_uses_metadata_only_and_classifies_age(
    tmp_path: Path,
) -> None:
    home = _seed_home(tmp_path)
    sessions = home / "sessions"
    old = sessions / (
        "rollout-2026-01-01T00-00-00-00000000-0000-0000-0000-000000000002.jsonl"
    )
    old.write_text("old sample\n", encoding="utf-8")
    unknown = sessions / "capture-00000000-0000-0000-0000-000000000003.jsonl"
    unknown.write_text("unknown sample\n", encoding="utf-8")
    now = time.time()
    for path in (old, unknown):
        os.utime(path, (now - 100 * 86_400, now - 100 * 86_400))

    report = local_state_audit.audit_retention(home, retention_days=90, now=now)
    rendered = json.dumps(report)

    assert report["groups"]["KEEP"]["count"] == 1
    assert report["groups"]["ARCHIVE"]["count"] == 1
    assert report["groups"]["REVIEW_REQUIRED"]["count"] == 1
    assert report["session_content_read"] is False
    assert report["deletion_performed"] is False
    assert "old sample" not in rendered
    assert old.name not in rendered
    assert "unknown sample" not in rendered
    assert unknown.name not in rendered


def test_backup_rejects_target_outside_private_codex_backup_root(
    tmp_path: Path,
) -> None:
    home = _seed_home(tmp_path)

    with pytest.raises(ValueError, match="under the Codex backups directory"):
        local_state_audit.create_backup(home, tmp_path / "unsafe-backup")


def test_restore_rejects_backup_outside_private_codex_backup_root(
    tmp_path: Path,
) -> None:
    home = _seed_home(tmp_path)

    with pytest.raises(ValueError, match="under the Codex backups directory"):
        local_state_audit.restore_backup(home, tmp_path / "unsafe-backup")


@pytest.mark.parametrize(
    "candidate",
    (
        "/tmp/job.py",
        "/var/tmp/job.py",
        r"C:\\Users\\runner\\AppData\\Local\\Temp\\job.py",
    ),
)
def test_rule_classifier_rejects_temporary_path_tokens(candidate: str) -> None:
    assert local_state_audit._rule_class(["python", candidate], "allow") == (
        "REMOVE",
        "temporary_path",
    )


def test_parse_rule_rejects_maliciously_large_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast

    eval_called = False

    def mock_eval(node_or_string: str, **kwargs: object) -> list[str]:
        nonlocal eval_called
        eval_called = True
        return ["mocked"]

    monkeypatch.setattr(ast, "literal_eval", mock_eval)

    line_long = 'prefix_rule(pattern=["' + "A" * 5000 + '"], decision="allow")'
    assert local_state_audit._parse_rule(line_long) is None
    assert not eval_called, "literal_eval should not be called for oversized input"

    line_normal = 'prefix_rule(pattern=["normal"], decision="allow")'
    assert local_state_audit._parse_rule(line_normal) is not None
    assert eval_called


def test_parse_rule_rejects_deeply_nested_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast

    eval_called = False

    def mock_eval(node_or_string: str, **kwargs: object) -> list[str]:
        nonlocal eval_called
        eval_called = True
        return ["mocked"]

    monkeypatch.setattr(ast, "literal_eval", mock_eval)

    nested = "[" * 200 + '"A"' + "]" * 200
    line_deep = f'prefix_rule(pattern={nested}, decision="allow")'
    assert local_state_audit._parse_rule(line_deep) is None
    assert not eval_called, "literal_eval should not be called for deeply nested input"


def test_parse_rule_rejects_evasion_bypass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast

    eval_called = False

    def mock_eval(node_or_string: str, **kwargs: object) -> list[str]:
        nonlocal eval_called
        eval_called = True
        return ["mocked"]

    monkeypatch.setattr(ast, "literal_eval", mock_eval)

    # Closing brackets inside a string that attempt to underflow the depth tracker
    # followed by deeply nested brackets to bypass the check.
    evasion_str = "['" + "]" * 200 + "', " + "[" * 200 + '"A"' + "]" * 200 + "]"
    line_evasion = f'prefix_rule(pattern={evasion_str}, decision="allow")'
    assert local_state_audit._parse_rule(line_evasion) is None
    assert not eval_called, "literal_eval should not be called for evasion payload"


@pytest.mark.parametrize(
    "prefix",
    (
        "f",
        "F",
        "fr",
        "fR",
        "Fr",
        "FR",
        "rf",
        "rF",
        "Rf",
        "RF",
        "t",
        "T",
        "tr",
        "tR",
        "Tr",
        "TR",
        "rt",
        "rT",
        "Rt",
        "RT",
    ),
)
def test_parse_rule_rejects_interpolated_strings_before_literal_eval(
    prefix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_eval(*args: object, **kwargs: object) -> None:
        pytest.fail("literal_eval must not see an interpolated string")

    monkeypatch.setattr(local_state_audit.ast, "literal_eval", fail_eval)
    nested = "[" * 11 + "1" + "]" * 11
    raw_pattern = f'["safe", {prefix}"{{{nested}}}"]'
    assert (
        local_state_audit._parse_rule(
            f'prefix_rule(pattern={raw_pattern}, decision="allow")'
        )
        is None
    )


@pytest.mark.parametrize(
    "raw_pattern",
    (
        '[f"""{[1]}"""]',
        "[Fr'''{[1]}''']",
        r"""[f"escaped \" quote {[1]}"]""",
        '[t"""{[1]}"""]',
        "[Tr'''{[1]}''']",
        r"""[t"escaped \" quote {[1]}"]""",
    ),
)
def test_parse_rule_rejects_triple_and_escaped_interpolated_strings_before_literal_eval(
    raw_pattern: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_eval(*args: object, **kwargs: object) -> None:
        pytest.fail("literal_eval must not see an interpolated string")

    monkeypatch.setattr(local_state_audit.ast, "literal_eval", fail_eval)
    assert (
        local_state_audit._parse_rule(
            f'prefix_rule(pattern={raw_pattern}, decision="allow")'
        )
        is None
    )


@pytest.mark.parametrize(
    ("raw_pattern", "expected"),
    (
        # Brackets inside string literals are content, not structural nesting.
        ('["' + "[" * 11 + '"]', ["[" * 11]),
        ("['" + "]" * 11 + "']", ["]" * 11]),
        ('["' + "{(" * 6 + '"]', ["{(" * 6]),
        # Escaped quotes and backslashes must not confuse the string tracker.
        ('["\\"' + "[" * 11 + '"]', ['"' + "[" * 11]),
        ('["\\\\' + "]" * 11 + '"]', ["\\" + "]" * 11]),
        ("['\\'" + "[" * 11 + "']", ["'" + "[" * 11]),
        # Triple-quoted strings keep bracket content inside the literal.
        ('["""' + "[" * 11 + '"""]', ["[" * 11]),
        # Prefix-like text inside an ordinary literal remains valid content.
        ("[\"ordinary f'{[1]}'\"]", ["ordinary f'{[1]}'"]),
        ('["""ordinary rf\'{[1]}\'"""]', ["ordinary rf'{[1]}'"]),
        (r"""["ordinary f\"{[1]}\""]""", ['ordinary f"{[1]}"']),
        ("[\"ordinary t'{[1]}'\"]", ["ordinary t'{[1]}'"]),
        ('["""ordinary rt\'{[1]}\'"""]', ["ordinary rt'{[1]}'"]),
        # Mixed quoting: the opposite quote char is plain content.
        ('["' + "'" + '", ' + "'" + "[" * 11 + "'" + "]", ["'", "[" * 11]),
    ),
)
def test_parse_rule_ignores_brackets_inside_string_literals(
    raw_pattern: str,
    expected: list[str],
) -> None:
    line = f'prefix_rule(pattern={raw_pattern}, decision="allow")'
    assert local_state_audit._parse_rule(line) == (expected, "allow")


def test_parse_rule_string_closers_do_not_mask_real_depth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast

    eval_called = False

    def mock_eval(node_or_string: str, **kwargs: object) -> list[str]:
        nonlocal eval_called
        eval_called = True
        return ["mocked"]

    monkeypatch.setattr(ast, "literal_eval", mock_eval)

    # Closers inside the first string must not offset the real depth-11 nesting.
    masked = '["' + "]" * 9 + '", ' + "[" * 10 + '"x"' + "]" * 10 + "]"
    line_masked = f'prefix_rule(pattern={masked}, decision="allow")'
    assert local_state_audit._parse_rule(line_masked) is None
    assert not eval_called, "literal_eval should not be called for masked depth"


def test_parse_rule_depth_boundary_ten_passes_eleven_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast

    eval_called = False

    def mock_eval(node_or_string: str, **kwargs: object) -> list[str]:
        nonlocal eval_called
        eval_called = True
        return ["mocked"]

    monkeypatch.setattr(ast, "literal_eval", mock_eval)

    depth_ten = "[" * 10 + '"x"' + "]" * 10
    line_ten = f'prefix_rule(pattern={depth_ten}, decision="allow")'
    assert local_state_audit._parse_rule(line_ten) == (["mocked"], "allow")
    assert eval_called, "literal_eval should run for structural depth 10"

    eval_called = False
    depth_eleven = "[" * 11 + '"x"' + "]" * 11
    line_eleven = f'prefix_rule(pattern={depth_eleven}, decision="allow")'
    assert local_state_audit._parse_rule(line_eleven) is None
    assert not eval_called, "literal_eval should not run for structural depth 11"


def test_parse_rule_allowed_depth_still_requires_string_items() -> None:
    # Depth-10 nested list parses via real literal_eval but violates list[str].
    nested = "[" * 10 + '"x"' + "]" * 10
    line_nested = f'prefix_rule(pattern={nested}, decision="allow")'
    assert local_state_audit._parse_rule(line_nested) is None


def test_parse_rule_rejects_recursion_and_memory_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ast

    def mock_eval_recursion(*args: object, **kwargs: object) -> None:
        raise RecursionError("mocked recursion error")

    monkeypatch.setattr(ast, "literal_eval", mock_eval_recursion)
    # Should return None, not crash
    assert (
        local_state_audit._parse_rule('prefix_rule(pattern=["test"], decision="allow")')
        is None
    )

    def mock_eval_memory(*args: object, **kwargs: object) -> None:
        raise MemoryError("mocked memory error")

    monkeypatch.setattr(ast, "literal_eval", mock_eval_memory)
    # Should return None, not crash
    assert (
        local_state_audit._parse_rule('prefix_rule(pattern=["test"], decision="allow")')
        is None
    )
