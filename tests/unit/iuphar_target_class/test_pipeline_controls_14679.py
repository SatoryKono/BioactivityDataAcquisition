"""Автономные контроли 14679: обмен классов, потеря второго подкласса,
расхождение промежуточного/итогового статуса, смена источника без смены метки.

Данные — фикстуры, не требуют Delta. Итоговая приёмка — после #14627/#14628
на реальных Delta-чтениях.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def _aggregate_counts(rows):
    """Упрощённый агрегат как в старом ядре: суммарные счётчики."""
    filled = sum(1 for r in rows if r.get("effective_class"))
    subclass_total = sum(len(r.get("effective_subclasses") or []) for r in rows)
    return {"filled": filled, "subclass_total": subclass_total}


def _by_identity(rows):
    indexed = {}
    for row in rows:
        key = (
            row["target_id"],
            row.get("entity_id"),
            row.get("taxon"),
            row.get("component_id"),
        )
        if key in indexed:
            raise ValueError(f"Duplicate key {key!r}")
        indexed[key] = row
    return indexed


def _full_key_compare(expected, actual):
    """Сопоставить полные ключи и проверить атрибуты каждой записи."""
    exp_map = _by_identity(expected)
    act_map = _by_identity(actual)
    diffs = []
    checks = (
        ("effective_class", "class_mismatch"),
        ("effective_subclasses", "subclass_mismatch"),
        ("effective_source", "source_mismatch"),
        ("decision_status", "status_mismatch"),
        ("evidence", "evidence_mismatch"),
    )
    for key in dict.fromkeys((*exp_map, *act_map)):
        left = exp_map.get(key)
        right = act_map.get(key)
        if left is None or right is None:
            diffs.append((key, "missing_key", left, right))
            continue
        for field, reason in checks:
            before, after = left.get(field), right.get(field)
            if field == "effective_subclasses":
                before, after = sorted(before or []), sorted(after or [])
            if before != after:
                diffs.append((key, reason, before, after))
    return diffs


def test_full_key_compare_preserves_multiple_components():
    """Одноимённые мишени с разными компонентами проверяются отдельно."""
    first = {"target_id": "A", "entity_id": "E", "taxon": "9606", "component_id": "1"}
    second = {**first, "component_id": "2"}
    assert not _full_key_compare([first, second], [second, first])
    changes = _full_key_compare([first, second], [{**first, "taxon": "10090"}, second])
    assert [change[1] for change in changes] == ["missing_key", "missing_key"]
    with pytest.raises(ValueError, match="Duplicate key"):
        _full_key_compare([first], [first, first])


def test_aggregate_counts_miss_swapped_classes():
    """Перестановка классов между двумя ID при неизменных суммах — агрегат не ловит."""
    expected = [
        {
            "target_id": "A",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
        },
        {
            "target_id": "B",
            "effective_class": "Receptor",
            "effective_subclasses": ["GPCR"],
        },
    ]
    # swapped
    actual = [
        {
            "target_id": "A",
            "effective_class": "Receptor",
            "effective_subclasses": ["GPCR"],
        },
        {
            "target_id": "B",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
        },
    ]
    assert _aggregate_counts(expected) == _aggregate_counts(actual), (
        "агрегат должен совпасть"
    )
    diffs = _full_key_compare(expected, actual)
    # должны найти 2 mismatch по class+subclass
    assert len(diffs) >= 2
    assert any(d[1] == "class_mismatch" for d in diffs)


def test_aggregate_counts_miss_lost_second_subclass():
    """Потеря второго подкласса при сохранении ненулевого списка — агрегат по filled не ловит."""
    expected = [
        {
            "target_id": "X",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase", "Transferase"],
        },
    ]
    actual = [
        {
            "target_id": "X",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
        },
    ]
    # filled одинаков (1), subclass_total различается — но если проверять только filled, потеря не видна
    assert _aggregate_counts(expected)["filled"] == _aggregate_counts(actual)["filled"]
    diffs = _full_key_compare(expected, actual)
    assert any(d[1] == "subclass_mismatch" for d in diffs)
    # контроль 14679 должен требовать проверку каждого утраченного элемента даже при сохранении непустого списка


def test_intermediate_vs_final_status_divergence():
    """Transcription factor Jun: resolved в ядре vs requires_review в проекции."""
    core_result = {
        "target_id": "CHEMBL_TFJUN",
        "effective_class": "Transcription factor",
        "decision_status": "resolved",
        "effective_subclasses": [],
    }
    final_result = {
        "target_id": "CHEMBL_TFJUN",
        "effective_class": "Transcription factor",
        "decision_status": "requires_review",
        "effective_subclasses": [],
    }
    # агрегат по классам совпадает, статусы — нет
    diffs = _full_key_compare([core_result], [final_result])
    assert any(d[1] == "status_mismatch" for d in diffs)
    # 14679 требует раздельно показать число решений ядра, проекции и подтверждённых чтением строк


def test_source_change_without_label_change_must_be_detected():
    """Изменение источника без изменения метки — отдельный сигнал."""
    expected = [
        {
            "target_id": "Y",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
            "effective_source": "rule_A",
            "decision_status": "resolved",
        }
    ]
    actual = [
        {
            "target_id": "Y",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
            "effective_source": "rule_B",
            "decision_status": "resolved",
        }
    ]
    assert _aggregate_counts(expected) == _aggregate_counts(actual)
    diffs = _full_key_compare(expected, actual)
    assert any(d[1] == "source_mismatch" for d in diffs)
    # 14679: смена SHA-256 и служебных метаданных учитывается отдельно, но смена источника без метки — ловится


def test_full_key_compare_detects_evidence_loss():
    """Отсутствие доказательства при сохранении метки — тоже mismatch (evidence отдельно)."""
    expected = [
        {
            "target_id": "Z",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
            "evidence": ["PMID:1"],
        }
    ]
    actual = [
        {
            "target_id": "Z",
            "effective_class": "Enzyme",
            "effective_subclasses": ["Kinase"],
            "evidence": [],
        }
    ]
    diffs = _full_key_compare(expected, actual)
    assert [change[1] for change in diffs] == ["evidence_mismatch"]
