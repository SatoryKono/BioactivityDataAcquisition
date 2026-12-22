"""TC-RF-218 (#14668): keep unverified duplicate candidates and lock the inventory."""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from bioetl.application.composite.helpers import (
    target_classification_features as features,
)
from bioetl.application.composite.helpers.target_classification_features import row_hash
from bioetl.domain.composite import target_classification_hash as domain_hash
from bioetl.domain.composite.enriched_target_features import (
    composite_classification_fields_for_version,
)
from bioetl.domain.composite.target_classification_hash import (
    SOURCE_HASH_FIELD,
    composite_target_classification_hash,
)
from bioetl.domain.config.composite_classification_features import (
    COMPOSITE_CLASSIFICATION_OWNER,
)
from bioetl.domain.config.target_classification import (
    target_classification_fields_for_version,
)
from bioetl.domain.normalization.target_effective_subclass import (
    EFFECTIVE_SUBCLASS_VERSION,
    valid_effective_subclasses,
)
from bioetl.domain.normalization.target_effective_subclass_scope import (
    L2A_PROFILE,
    L2B_PROFILE,
    L2C_PROFILE,
)
from bioetl.domain.normalization.target_effective_subclass_v4 import (
    EFFECTIVE_SUBCLASS_V4_VERSION,
)
from bioetl.domain.normalization.target_subclass_reviews import (
    valid_reviewed_working_subclass,
)

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_EVIDENCE = _ROOT / "reports/evidence/target-gold-v13"
_REGISTRY = json.loads((_EVIDENCE / "tc-rf-218-duplicate-registry.json").read_bytes())
_PROFILE_005 = "4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477"


def _outcome(
    fn: Callable[[Mapping[str, object]], str | None], row: Mapping[str, object]
):
    try:
        return ("ok", fn(row))
    except Exception as exc:
        return ("err", f"{type(exc).__name__}:{exc}")


def _hash_cases() -> list[tuple[str, dict[str, object]]]:
    classified = {
        "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
        "target_id": "CHEMBL1",
        "content_hash": "old",
        SOURCE_HASH_FIELD: "a" * 64,
        "local_status": "resolved",
        "_tech": "x",
        "note": None,
    }
    missing_source = dict(classified)
    del missing_source[SOURCE_HASH_FIELD]
    return [
        ("missing_owner_missing_hash", {}),
        ("missing_owner_none_hash", {"content_hash": None}),
        ("missing_owner_empty_hash", {"content_hash": ""}),
        ("missing_owner_ws_hash", {"content_hash": "  "}),
        ("missing_owner_padded_hash", {"content_hash": "  abc  "}),
        ("missing_owner_int_hash", {"content_hash": 123}),
        (
            "other_owner_hash",
            {"target_classification_owner": "other", "content_hash": "deadbeef"},
        ),
        ("owner_none", {"target_classification_owner": None, "content_hash": "abc"}),
        ("classified_missing_source", missing_source),
        ("classified_source_none", {**classified, SOURCE_HASH_FIELD: None}),
        ("classified_source_empty", {**classified, SOURCE_HASH_FIELD: ""}),
        ("tech_changed", {**classified, "_tech": "changed"}),
        ("content_hash_changed", {**classified, "content_hash": "changed"}),
        ("source_substituted", {**classified, SOURCE_HASH_FIELD: "f" * 64}),
        ("owner_switched", {**classified, "target_classification_owner": "legacy"}),
        ("business_changed", {**classified, "local_status": "rejected"}),
        ("business_ws", {**classified, "local_status": "  resolved  "}),
        ("list_value", {**classified, "local_subclasses": ["A", "B"]}),
        ("bool_value", {**classified, "species_group_flag": False}),
        ("float_value", {**classified, "score": 1.234567890123}),
        ("nested_dict", {**classified, "payload": {"b": 1, "a": 2}}),
        ("recompute_base", classified),
        ("tech_stable_left", classified),
        ("tech_stable_right", {**classified, "_tech": "changed"}),
    ]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_registry_blocks_deletion_until_dependencies_and_full_tables() -> None:
    assert _REGISTRY["issue"] == 14668
    assert _REGISTRY["decision"] == "BLOCKED"
    assert _REGISTRY["deleted"] == []
    assert _REGISTRY["dependencies"]["14664"]["state"] == "open"
    assert _REGISTRY["dependencies"]["14667"]["state"] == "open"
    assert _REGISTRY["dependencies"]["14666"]["merge_sha"] == (
        "2b522a75e440a9b65270481cc8c78f594127cccf"
    )
    assert _REGISTRY["common_path"]["status"] == "NOT_RUN"
    assert _REGISTRY["historical_ec_refusals"]["status"] == "NOT_RUN"
    assert _REGISTRY["excluded_silver_keys"]["status"] == "NOT_RUN"
    assert all(item["decision"] == "KEEP" for item in _REGISTRY["kept"])
    assert {item["id"] for item in _REGISTRY["kept"]} >= {
        "HASH-ROW",
        "FIELDS-TARGET-COMPOSITE",
        "PROFILE-PINS",
        "WORKING-VS-EFFECTIVE",
        "PROJECTION-VERSIONS",
    }


def test_hash_pair_matches_on_required_control_cases() -> None:
    cases = _hash_cases()
    assert len(cases) == _REGISTRY["hash_pair_controls"]["cases"] == 24
    mismatches = [
        name
        for name, row in cases
        if _outcome(row_hash, row)
        != _outcome(composite_target_classification_hash, row)
    ]
    assert mismatches == []
    assert _REGISTRY["hash_pair_controls"]["mismatches"] == 0
    assert _REGISTRY["hash_pair_controls"]["status"] == "CONTROL_MATCH_ONLY"
    base = cases[-3][1]
    assert (
        row_hash(base) == row_hash(base) == composite_target_classification_hash(base)
    )
    assert row_hash({**base, "_tech": "changed"}) == row_hash(base)
    assert row_hash({**base, SOURCE_HASH_FIELD: "f" * 64}) != row_hash(base)
    missing = dict(base)
    del missing[SOURCE_HASH_FIELD]
    assert _outcome(row_hash, missing) == (
        "err",
        "ValueError:classified target row lacks source hash provenance",
    )


def test_hash_pair_canonical_payload_bytes_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, list[object]] = {"application": [], "domain": []}

    def _capture(bucket: str):
        def _inner(
            record: object, provider: str, *args: object, **kwargs: object
        ) -> str:
            captured[bucket].append((provider, record))
            return "0" * 64

        return _inner

    monkeypatch.setattr(features, "generate_content_hash", _capture("application"))
    monkeypatch.setattr(domain_hash, "generate_content_hash", _capture("domain"))
    row = {
        "target_classification_owner": COMPOSITE_CLASSIFICATION_OWNER,
        "target_id": "CHEMBL1",
        "content_hash": "old",
        SOURCE_HASH_FIELD: "a" * 64,
        "local_status": "resolved",
        "_tech": "x",
    }
    assert row_hash(row) == composite_target_classification_hash(row) == "0" * 64
    assert captured["application"] == captured["domain"]
    assert captured["application"][0][0] == "composite_target"


def test_target_and_composite_field_lists_are_paired_contracts() -> None:
    target = set(target_classification_fields_for_version("3.7.0"))
    composite = set(composite_classification_fields_for_version("1.7.0"))
    assert len(target) == 32
    assert len(composite) == 25
    assert target - composite == {
        "classification_evidence_refs",
        "conflict_codes",
        "iuphar_source_completeness",
        "iuphar_type_raw",
        "local_rule_ids",
        "local_status",
        "local_subclasses",
    }
    assert composite <= target
    counts = next(
        item["field_counts"]
        for item in _REGISTRY["kept"]
        if item["id"] == "FIELDS-TARGET-COMPOSITE"
    )
    assert counts["3.7.0"] == 32
    assert counts["1.7.0"] == 25
    assert len(target_classification_fields_for_version("4.0.0")) == 33
    assert len(composite_classification_fields_for_version("2.0.0")) == 26


def test_historical_profile_pins_match_template_bytes() -> None:
    pins = {
        "configs/reference/iuphar/v37-offline-005/profile-offline.template.json": _PROFILE_005,
        "configs/reference/iuphar/v37-offline-l2a/profile-offline.template.json": L2A_PROFILE,
        "configs/reference/iuphar/v37-offline-l2b/profile-offline.template.json": L2B_PROFILE,
        "configs/reference/iuphar/v37-offline-l2c/profile-offline.template.json": L2C_PROFILE,
    }
    for relative, expected in pins.items():
        assert _sha256(_ROOT / relative) == expected
    registry_pins = next(
        item for item in _REGISTRY["kept"] if item["id"] == "PROFILE-PINS"
    )
    assert registry_pins["pins"]["005"]["sha256"] == _PROFILE_005
    assert registry_pins["pins"]["L2A"]["sha256"] == L2A_PROFILE
    assert registry_pins["pins"]["L2B"]["sha256"] == L2B_PROFILE
    assert registry_pins["pins"]["L2C"]["sha256"] == L2C_PROFILE


def test_working_and_effective_checks_remain_distinct() -> None:
    assert valid_reviewed_working_subclass is not valid_effective_subclasses
    assert EFFECTIVE_SUBCLASS_VERSION == "1.1.0"
    assert EFFECTIVE_SUBCLASS_V4_VERSION == "1.2.0"
    assert EFFECTIVE_SUBCLASS_VERSION != EFFECTIVE_SUBCLASS_V4_VERSION


def test_published_ec_refusal_membership_and_layer_balance() -> None:
    with (_EVIDENCE / "rf100-sample-control.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    silver_only = {
        row["target_id"] for row in rows if row["cohort"] == "ec_silver_out_of_gold"
    }
    in_gold = {row["target_id"] for row in rows if row["cohort"] == "ec_silver_in_gold"}
    assert in_gold == set(_REGISTRY["historical_ec_refusals"]["ids_in_gold"])
    assert silver_only == set(_REGISTRY["historical_ec_refusals"]["ids_silver_only"])
    assert "CHEMBL1641338" in silver_only
    assert len(in_gold) + len(silver_only) == 9
    with (_EVIDENCE / "rf100-layer-diff.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        layers = {row["step"]: row for row in csv.DictReader(handle)}
    assert int(layers["silver_current"]["rows"]) == 10714
    assert int(layers["gold_v13"]["rows"]) == 9142
    assert 10714 - 1326 - 245 - 1 == 9142


def test_silver_only_refusal_reason_change_forbids_deletion() -> None:
    before = {
        "target_id": "CHEMBL1641338",
        "layer": "silver",
        "ec_refusal_reason": "missing_component_binding",
    }
    after = {**before, "ec_refusal_reason": "substituted_reason"}
    gold_before = {"target_id": "CHEMBL1641338", "present_in_gold": False}
    gold_after = dict(gold_before)
    silver_changed = before != after
    gold_unchanged = gold_before == gold_after
    assert silver_changed and gold_unchanged
    assert _REGISTRY["negative_control"]["target_id"] == "CHEMBL1641338"
    assert _REGISTRY["negative_control"]["status"] == "PROTOCOL_ONLY"
    assert _REGISTRY["deleted"] == []
    assert _REGISTRY["decision"] == "BLOCKED"


def _check_named_inventory(doc: dict) -> None:
    expected = {row["id"]: row for row in _REGISTRY["kept"]}
    rows = doc["rules"]
    assert doc["issue"] == 14862 and doc["parent"] == _REGISTRY["issue"]
    assert doc["unaccounted"] == []
    assert doc["deletion_authorized"] is False
    assert len(rows) == len(expected) == 7
    assert {row["id"] for row in rows} == set(expected)
    pins = doc["sha256"]
    assert pins[doc["registry"]] == _sha256(
        _EVIDENCE / "tc-rf-218-duplicate-registry.json"
    )
    # Freeze the historical manifest without locking unrelated future source edits.
    assert doc["base_sha"] == "114f0ba506d6fd81818bde5c24a1e78916890e2a"
    assert hashlib.sha256(json.dumps(pins, sort_keys=True).encode()).hexdigest() == (
        "5984ee419efa63e41d3c515975e5e35e0210dfbbd77998474bee8b6c049ee49c"
    )
    for row in rows:
        original = expected[row["id"]]
        assert row["kind"] == original["kind"]
        candidate = row["id"] == "HASH-ROW"
        assert row["disposition"] == ("compare_in_14863" if candidate else "excluded")
        assert row["reason"].strip() and row["versions"] and row["layers"]
        definitions = row["definitions"]
        assert definitions
        for definition in definitions:
            assert definition["path"] in pins
            assert (
                definition["owner"] and definition["symbol"] and definition["line"] > 0
            )
            assert all(ref.split("#")[0] in pins for ref in definition["imports"])
        if "left" in original:
            assert [(d["path"], d["symbol"]) for d in definitions] == [
                (original[side]["path"], original[side]["symbol"])
                for side in ("left", "right")
            ]
        if "pins" in original:
            assert set(row["versions"]) == set(original["pins"])
            for name, pin in original["pins"].items():
                assert pins[row["versions"][name]["path"]] == pin["sha256"]


def test_named_inventory_covers_all_retained_rules() -> None:
    doc = json.loads((_EVIDENCE / "tc-rf-218-rule-inventory.json").read_bytes())
    assert len({row["id"] for row in doc["rules"]}) == 7
    _check_named_inventory(doc)


@pytest.mark.parametrize(
    "fault", ["missing", "duplicate", "promoted", "repinned", "deletion"]
)
def test_named_inventory_rejects_unsupported_claims(fault: str) -> None:
    doc = json.loads((_EVIDENCE / "tc-rf-218-rule-inventory.json").read_bytes())
    rows = doc["rules"]
    if fault == "missing":
        rows.pop()
    elif fault == "duplicate":
        rows[-1] = rows[0]
    elif fault == "promoted":
        rows[1]["disposition"] = "compare_in_14863"
    elif fault == "repinned":
        doc["sha256"][rows[0]["definitions"][0]["path"]] = "0" * 64
    else:
        doc["deletion_authorized"] = True
    with pytest.raises(AssertionError):
        _check_named_inventory(doc)


_COMPAT = json.loads((_EVIDENCE / "tc-rf-218-rule-compatibility.json").read_bytes())


def test_rf218_compares_full_inputs_and_the_excluded_keys() -> None:
    assert _COMPAT["inventory_sha256"] == _sha256(
        _EVIDENCE / "tc-rf-218-rule-inventory.json"
    )
    assert _COMPAT["removed"] == []
    assert _COMPAT["authorization"] == "NO_GO"
    assert "#14667" in _COMPAT["remaining"]
    assert _COMPAT["inputs"]["silver"]["version"] == 24
    assert _COMPAT["inputs"]["gold"]["version"] == 13
    for name, size in (("silver", 10714), ("gold", 9142), ("excluded", 1572)):
        result = _COMPAT["comparisons"][name]
        assert result["rows"] == size
        assert result["mismatches"] == 0
        assert set(result["digests"]) == {
            "ids",
            "retained",
            "business",
            "material",
            "evidence",
        }
        assert all(len(bytes.fromhex(d)) == 32 for d in result["digests"].values())
    assert _COMPAT["exclusion_counts"] == {
        "unicellular": 1326,
        "acellular": 245,
        "multicellular": 1,
    }
    for case, row in _hash_cases():
        expected = tuple(_COMPAT["controls"][case][0])
        assert _outcome(row_hash, row) == expected
        assert _outcome(composite_target_classification_hash, row) == expected


def test_rf218_profile_replay_preserves_all_nine_refusals() -> None:
    historical = _REGISTRY["historical_ec_refusals"]
    included = set(historical["ids_in_gold"])
    excluded = set(historical["ids_silver_only"])
    keys = {f"silver/{tid}" for tid in included | excluded}
    keys.update(f"gold/{tid}" for tid in included)
    profiles = set(historical["profiles"])
    assert set(_COMPAT["profiles"]) == profiles
    pins = next(
        rule["pins"] for rule in _REGISTRY["kept"] if rule["id"] == "PROFILE-PINS"
    )
    for name, replay in _COMPAT["profiles"].items():
        assert replay["profile_sha256"] == pins[name]["sha256"]
        assert set(replay["refusals"]) == keys
        for refusal in replay["refusals"].values():
            assert refusal["component"] and refusal["accession"]
            assert refusal["diagnostic"] == "missing_component_binding"
    assert {item["profile"] for item in _COMPAT["negative"]} == profiles
    for item in _COMPAT["negative"]:
        assert item["id"] == "silver/CHEMBL1641338"
        assert item["decision"] == "REJECT_DELETION"
        records = _COMPAT["profiles"][item["profile"]]["refusals"]
        changed = dict(records)
        key = item["id"]
        changed[key] = {**records[key], "diagnostic": "substituted_reason"}
        for layer in ("silver", "gold"):
            for suffix, rows in (("before", records), ("after", changed)):
                selected = {k: v for k, v in rows.items() if k.startswith(layer + "/")}
                content = json.dumps(selected, sort_keys=True, separators=(",", ":"))
                assert (
                    hashlib.sha256(content.encode()).hexdigest()
                    == item[f"{layer}_{suffix}"]
                )
        assert item["silver_before"] != item["silver_after"]
        assert item["gold_before"] == item["gold_after"]


@pytest.mark.parametrize("pair", _COMPAT["schemas"])
def test_rf218_supported_field_projections(pair: dict) -> None:
    target = set(target_classification_fields_for_version(pair["target"]))
    composite = set(composite_classification_fields_for_version(pair["composite"]))
    assert composite <= target
    assert len(target) == pair["target_columns"]
    assert len(composite) == pair["composite_columns"]
    assert pair["probes"] == 2 * (9 + 3)
    assert set(pair["unavailable_in_v13"]) == target - set(
        target_classification_fields_for_version("3.7.0")
    )
