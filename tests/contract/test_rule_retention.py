"""TC-RF-218. Historical agreement does not authorize deletion."""

from __future__ import annotations

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from deltalake import DeltaTable

from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from bioetl.domain.transformations.hashing import (
    canonical_json_dumps,
    normalize_for_hash,
    generate_content_hash,
)
from bioetl.infrastructure.adapters.iuphar import (
    IupharTargetClassificationAdapter,
    load_profile,
)
from tests.unit.iuphar_target_class import test_tc_rf_218_duplicate_registry as checks

pytestmark = [pytest.mark.contracts, pytest.mark.no_api]
ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "reports/evidence/target-gold-v13"
REPORT = ROOT / "reports/evidence/14864/retention.json"
PRIOR = checks._COMPAT
ARCHIVE = ("RF218_SILVER", "RF218_GOLD", "RF218_PROFILES")
BASE = "e9c311bd842ce561c51ae7cd27581e49a442ea06"


def _json(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def _sha(data):
    return sha256(data).hexdigest()


def _snapshot(layer, path):
    pin = PRIOR["inputs"][layer]
    table = DeltaTable(path, version=pin["version"])
    assert table.version() == pin["version"] and table.metadata().id == pin["delta_id"]
    assert (
        _sha((path / "_delta_log" / f"{table.version():020d}.json").read_bytes())
        == pin["log"]
    )
    files = [Path(uri).resolve() for uri in table.file_uris()]
    assert all(f.is_relative_to(path.resolve()) for f in files)
    assert sorted(_sha(f.read_bytes()) for f in files) == sorted(pin["parts"])
    records = table.to_pyarrow_dataset().to_table().to_pylist()
    rows = {r["target_id"]: r for r in records}
    assert len(rows) == len(records) == pin["rows"]
    assert (
        _sha("".join(key + "\n" for key in sorted(rows)).encode()) == pin["ids_sha256"]
    )
    return rows


def _compare(rows):
    # Trace the actual provider and material handed to the shared hash function.
    captured = []

    def observe(record, provider):
        captured.append(
            (provider + canonical_json_dumps(normalize_for_hash(record))).encode()
        )
        return generate_content_hash(record, provider)

    digests = {
        k: sha256() for k in ("ids", "retained", "business", "material", "evidence")
    }

    def update(name, value):
        digests[name].update(_json(value) + b"\n")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(checks.features, "generate_content_hash", observe)
        patch.setattr(checks.domain_hash, "generate_content_hash", observe)
        for key in sorted(rows):
            row = rows[key]
            update("ids", key)
            update(
                "evidence", [key, row["target_subclass_evidence"], row["ec_evidence"]]
            )
            retained = checks._outcome(checks.row_hash, row)
            assert (
                retained
                == checks._outcome(checks.composite_target_classification_hash, row)
                == ("ok", row["content_hash"])
            )
            update("retained", [key, retained])
            envelope = {
                **row,
                "target_classification_owner": checks.COMPOSITE_CLASSIFICATION_OWNER,
                checks.SOURCE_HASH_FIELD: row["content_hash"],
            }
            business = checks._outcome(checks.row_hash, envelope)
            assert business == checks._outcome(
                checks.composite_target_classification_hash, envelope
            )
            left, right = captured
            assert left == right and business == ("ok", _sha(left))
            update("business", [key, business])
            update("material", [key, _sha(left)])
            captured.clear()
    return {
        "rows": len(rows),
        "mismatches": 0,
        "digests": {k: h.hexdigest() for k, h in digests.items()},
    }


def _tables():
    silver, gold = (
        _snapshot(layer, Path(os.environ[env]))
        for layer, env in zip(("silver", "gold"), ARCHIVE[:2], strict=True)
    )
    assert len(silver) == 10714 and len(gold) == 9142 and gold.keys() < silver.keys()
    return {
        "silver": silver,
        "gold": gold,
        "excluded": {k: v for k, v in silver.items() if k not in gold},
    }


def _verify_refusals(layer, rows, adapter, prior, fields):
    from bioetl.domain.normalization.target_ec_decision import valid_ec_decision
    from bioetl.domain.normalization.target_subclass_decision import (
        valid_subclass_decision,
    )

    subset = {k.split("/")[1]: v for k, v in prior.items() if k.startswith(layer + "/")}
    assert len(subset) == (9 if layer == "silver" else 3)
    inputs = {
        k: TargetClassificationInput(f"{layer}:{k}", {f: rows[k][f] for f in fields})
        for k in subset
    }
    args = {"run_id": PRIOR["run_id"], "run_started_at": PRIOR["run_started_at"]}
    reverse = adapter.classify_batch(tuple(reversed(inputs.values())), **args)
    batch = {r.input_row_id: r for r in reverse.results}
    assert len(batch) == len(reverse.results) == len(inputs)
    output = {}
    for k, item in inputs.items():
        direct = adapter.classify_record(
            item.business_data, input_row_id=item.input_row_id, **args
        )
        projection = dict(direct.projection)
        assert batch[item.input_row_id].projection == projection
        row = {**item.business_data, **projection}
        assert (
            valid_ec_decision(row)
            and valid_subclass_decision(row)
            and checks.valid_effective_subclasses(row)
        )
        with pytest.raises(
            ValueError, match="invalid candidate target decision before write"
        ):
            adapter.verify_candidate_decision(item, direct, **args)
        working = json.loads(projection["target_subclass_evidence"])
        ec = json.loads(projection["ec_evidence"])
        assert not working["accession"] and not working["component_id"]
        assert ec["accession"] and ec["component_id"]
        record = {
            "component": str(ec["component_id"]),
            "accession": ec["accession"],
            "ec_sha256": _sha(projection["ec_evidence"].encode()),
            "subclass_sha256": _sha(projection["target_subclass_evidence"].encode()),
            "diagnostic": "missing_component_binding",
            "evidence_reason": working["reason"],
        }
        assert record == {
            f: v for f, v in subset[k].items() if f != "classification_hash"
        }
        output[layer + "/" + k] = dict(
            record, projection_sha256=_sha(_json(projection))
        )
    return output


def _refusals(tables):
    ref = checks._REGISTRY["historical_ec_refusals"]
    assert set(ref["ids_silver_only"]) <= tables["excluded"].keys()
    assert set(ref["ids_in_gold"]) <= tables["gold"].keys()
    fields = json.loads((DOCS / "rf004c-regression.json").read_bytes())["input_fields"]
    profiles = Path(os.environ[ARCHIVE[2]])
    outcomes = {}
    for tag, data in PRIOR["profiles"].items():
        file = "profile-offline.json" if tag == "005" else tag.lower() + ".json"
        assert (
            _sha((profiles / "snapshot.json").read_bytes())
            == data["snapshot_manifest_sha256"]
        )
        profile = load_profile(
            profiles / file, data["profile_sha256"], require_acceptance=False
        )
        adapter = IupharTargetClassificationAdapter(profile, table_contract="3.7.0")
        records = {}
        for layer in ("silver", "gold"):
            records.update(
                _verify_refusals(
                    layer, tables[layer], adapter, data["refusals"], fields
                )
            )
        assert records.keys() == data["refusals"].keys()
        outcomes[tag] = records
    return outcomes


def _disposition(comparisons, profiles):
    if comparisons != PRIOR["comparisons"]:
        raise ValueError("unverified input or hash disagreement")
    if profiles.keys() != PRIOR["profiles"].keys():
        raise ValueError("incomplete historical replay")
    for tag, records in profiles.items():
        previous = PRIOR["profiles"][tag]["refusals"]
        if records.keys() != previous.keys():
            raise ValueError("incomplete history")
        for key, record in records.items():
            if set(record) != (set(previous[key]) - {"classification_hash"}) | {
                "projection_sha256"
            }:
                raise ValueError("wrong refusal fields")
            digest = record["projection_sha256"]
            if len(digest) != 64 or set(digest) - set("0123456789abcdef"):
                raise ValueError("invalid projection digest")
            if any(
                record[f] != v
                for f, v in previous[key].items()
                if f != "classification_hash"
            ):
                raise ValueError("refusal changed")
    return "KEEP"


def _passport(comparisons, profiles):
    inventory = json.loads((DOCS / "tc-rf-218-rule-inventory.json").read_bytes())
    checks._check_named_inventory(inventory)
    state = _disposition(comparisons, profiles)
    rules = {
        row["id"]: {
            "decision": state,
            "basis": PRIOR["rules"][row["id"]],
            "reason": row["reason"],
        }
        for row in inventory["rules"]
    }
    assert len(rules) == 7 and rules.keys() == PRIOR["rules"].keys()
    assert PRIOR["authorization"] == "NO_GO" and PRIOR["removed"] == []
    return {
        "issue": 14864,
        "parent": 14668,
        "base": BASE,
        "version": "TC-RF-218-retention-v1",
        "inventory_sha256": PRIOR["inventory_sha256"],
        "compatibility_sha256": _sha(
            (DOCS / "tc-rf-218-rule-compatibility.json")
            .read_bytes()
            .replace(b"\r\n", b"\n")
        ),
        "inputs": PRIOR["inputs"],
        "comparisons": comparisons,
        "profiles": {
            tag: {
                "sha256": PRIOR["profiles"][tag]["profile_sha256"],
                "projection_sha256": {
                    k: r["projection_sha256"] for k, r in records.items()
                },
                "refusal_details_sha256": _sha(
                    _json(
                        {
                            k: {f: v for f, v in r.items() if f != "projection_sha256"}
                            for k, r in records.items()
                        }
                    )
                ),
            }
            for tag, records in profiles.items()
        },
        "rules": rules,
        "unaccounted": [],
        "deleted": [],
        "deletion_authorized": False,
        "qualification_14667": "NOT_ESTABLISHED",
        "reason": "No established equivalence for all inputs and failure paths. Full qualification #14667 is still required.",
    }


def _published():
    raw = REPORT.read_bytes().replace(b"\r\n", b"\n")
    assert (
        _sha(raw) == "04a02b2dc081c494228d26420a764a97af6e1d735b17ff364ef9d45540cd3aa5"
    )
    receipt = json.loads(raw)
    profiles = {}
    for tag, data in PRIOR["profiles"].items():
        hashes = receipt["profiles"][tag]["projection_sha256"]
        profiles[tag] = {
            k: {
                **{f: v for f, v in r.items() if f != "classification_hash"},
                "projection_sha256": hashes[k],
            }
            for k, r in data["refusals"].items()
        }
    return receipt, profiles


def _archive():
    tables = _tables()
    comparisons = {layer: _compare(rows) for layer, rows in tables.items()}
    return _passport(comparisons, _refusals(tables))


@pytest.mark.parametrize(
    "mode", ["public"] + (["archive"] if any(os.getenv(k) for k in ARCHIVE) else [])
)
def test_no_removal(mode):
    receipt, profiles = _published()
    assert (
        receipt["compatibility_sha256"]
        == "62e0a716a486599e102266b439061345614aeab741a06aae86c24928046a76f6"
    )
    assert receipt == _passport(PRIOR["comparisons"], profiles)
    if mode == "archive":
        assert _archive() == receipt


@pytest.mark.parametrize("tag", ["005", "L2A", "L2B", "L2C"])
def test_silver_only_substitution(tag):
    _, profiles = _published()
    records = profiles[tag]
    original = {k: r.copy() for k, r in records.items() if k.startswith("gold/")}
    records["silver/CHEMBL1641338"]["diagnostic"] = "substituted_reason"
    assert original == {k: r for k, r in records.items() if k.startswith("gold/")}
    with pytest.raises(ValueError, match="refusal changed"):
        _disposition(PRIOR["comparisons"], profiles)


def test_incomplete_replay_or_changed_evidence():
    _, profiles = _published()
    comparisons = json.loads(_json(PRIOR["comparisons"]))
    comparisons["excluded"]["digests"]["evidence"] = "0" * 64
    with pytest.raises(ValueError, match="hash disagreement"):
        _disposition(comparisons, profiles)
    profiles["005"]["silver/CHEMBL1641338"]["projection_sha256"] = "invalid"
    with pytest.raises(ValueError, match="invalid projection digest"):
        _disposition(PRIOR["comparisons"], profiles)
    profiles["005"].pop("silver/CHEMBL1641338")
    with pytest.raises(ValueError, match="incomplete history"):
        _disposition(PRIOR["comparisons"], profiles)
    profiles.pop("005")
    with pytest.raises(ValueError, match="incomplete historical replay"):
        _disposition(PRIOR["comparisons"], profiles)
