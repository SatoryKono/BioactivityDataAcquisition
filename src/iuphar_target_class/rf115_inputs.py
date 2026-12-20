"""Pin the RF-115 blind input set before review, without emitting labels."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path
from zipfile import ZipFile

from iuphar_target_class.csv_io import read_csv_records
from iuphar_target_class.stage0.io import atomic_write_bytes, canonical_json_bytes

_ROOT = Path(__file__).resolve().parents[2]
_EVIDENCE = _ROOT / "reports/evidence/target-gold-v13"
_MANIFEST = _EVIDENCE / "rf115-inputs.json"
_PROTOCOL = _ROOT / "docs/plans/14634-protocol-A-verification-BLOCKED.md"
_RUN = "l2-14615-14636-20261218T1051Z/iuphar-classification-extension"
_OWNER = (
    "l2-14538/outputs/rf005c-e5216daa/approval-20261218-ec/rf005c-user-approved-979.csv"
)
_REVIEWER_ZIP = "reviewer-v2.zip"
_APPENDIX = (
    "closeout-14706-14724-20261219/14721/source-check/A-transcription-normalized.csv"
)
_APPENDIX_SHA = "543a68304fb653ebec4edd642e7df67568c9e077cb37267d996147541232ca4c"  # pragma: allowlist secret
_REFERENCES_SHA = "c55f3bfb8424269ebed4ac07a6b94f288bbfa90c3d9b6179fb3e9be82991369b"  # pragma: allowlist secret
_APPENDIX_IDS_SHA = "6a4df5ffd2b51a0d0bb6c9438038ff41063f369443fc76dce3f9037a070d1390"  # pragma: allowlist secret
_PARENT_IDS_SHA = "a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9"  # pragma: allowlist secret
_EXPECTED_SCREEN = {
    "appendix": 254,
    "parent_changes": 67,
    "ion_channels": 83,
    "receptors": 20,
    "owner_overlap": 0,
    "parent_overlap": 32,
    "outside_overlap": 7,
    "blind_overlap": 39,
    "rf008_keys": 112,
    "rf008_overlap": 16,
}
_CARDS = "blind-review-v2.csv"
_INSTRUCTIONS = "review-protocol-v2.md"
_DELIVERY_SHA = "49a27bf1f1994d53ae3eb172cdcd810b8ea45c8f51b26a3c94bc2bee95d4fee6"  # pragma: allowlist secret
_SELECTION_SHA = "559e955ef2d68ef898f32c6891276d9956ee36ab94ef554a05806c8a542dca02"  # pragma: allowlist secret
_GOLD_SHA = "390b31dca1393316f9da830a90e0f30cb1c6a2052bb1099e3d07cb4cf0188855"  # pragma: allowlist secret
_PARENT_SHA = "c43c977e70f3076d43259996355fff4a6466ff731be23f8e7fad560efe6ebf2c"  # pragma: allowlist secret
_INPUTS = (
    "target_id",
    "entity_id",
    "name",
    "organism",
    "taxon",
    "type",
    "component_id",
    "accession",
    "component_description",
    "species_group_flag",
)
Index = dict[str, dict[str, str]]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _id_sha(keys: set[str]) -> str:
    return _sha(("\n".join(sorted(keys)) + "\n").encode())


def _verify(data: bytes, name: str, digest: str) -> bytes:
    if _sha(data) != digest:
        raise ValueError(f"RF-115 input changed: {name}")
    return data


def _index(rows: tuple[dict[str, str], ...], size: int) -> Index:
    result = {row["target_id"]: row for row in rows}
    if len(rows) != size or len(result) != size or not all(result):
        raise ValueError("incomplete cohort, empty or duplicate target ID")
    return result


def _blind_cards(raw: bytes, fields: list[str], digest: str) -> Index:
    header, rows = read_csv_records(raw)
    if header != (*_INPUTS, *fields):
        raise ValueError("unauthorised blind review columns")
    for row in rows:
        if None in row or any(row[name] != "" for name in fields):
            raise ValueError("nonblank review or malformed card")
        if not all(row[name].strip() for name in _INPUTS):
            raise ValueError("missing blind input")
    cards = _index(rows, 1536)
    if _id_sha(set(cards)) != digest:
        raise ValueError("blind target ID substitution")
    return cards


def _review_csv(raw: bytes, members: dict[str, str]) -> bytes:
    with ZipFile(io.BytesIO(raw)) as packet:
        if sorted(packet.namelist()) != [_CARDS, _INSTRUCTIONS]:
            raise ValueError("unexpected or duplicate reviewer attachment")
        _verify(packet.read(_INSTRUCTIONS), _INSTRUCTIONS, members[_INSTRUCTIONS])
        return _verify(packet.read(_CARDS), _CARDS, members[_CARDS])


def _match(cards: Index, registry: Index, *, owner: bool) -> None:
    fields = {
        "name": "name",
        "component_id": "component_id",
        "accession": "uniprot_accession" if owner else "accession",
        "taxon": "taxon" if owner else "taxonomy_id",
    }
    if owner:
        fields.update(entity_id="entity_id", organism="organism")
    for key, row in registry.items():
        if key not in cards or any(cards[key][a] != row[b] for a, b in fields.items()):
            raise ValueError(f"blind identity mismatch: {key}")


def _screen_appendix(
    transcription: bytes,
    references: bytes,
    history: Index,
    owners: set[str],
    parents: set[str],
    outside: set[str],
) -> dict[str, object]:
    """Check cohort membership without exposing proposals or linking blind IDs."""
    rows = _index(read_csv_records(transcription)[1], 254)
    ids = set(rows)
    if _id_sha(ids) != _APPENDIX_IDS_SHA or not ids <= history.keys():
        raise ValueError("appendix cohort differs from RF-202 or Gold")
    changed = {key for key, row in rows.items() if row["route"] == "parent"}
    if _id_sha(changed) != _PARENT_IDS_SHA:
        raise ValueError("parent-change cohort differs from RF-202")
    refs = read_csv_records(references)[1]
    # Each RF-008 key can have several sources. Count keys, not citations.
    controls = {row["target_id"] for row in refs}
    channels = {key for key in ids if history[key]["v13"] == "Ion Channel"}
    receptors = {key for key in ids if history[key]["v13"] == "Receptor"}
    counts = {
        "appendix": len(ids),
        "parent_changes": len(changed),
        "ion_channels": len(channels),
        "receptors": len(receptors),
        "owner_overlap": len(ids & owners),
        "parent_overlap": len(ids & parents),
        "outside_overlap": len(ids & outside),
        "blind_overlap": len(ids & (owners | parents | outside)),
        "rf008_keys": len(controls),
        "rf008_overlap": len(ids & controls),
    }
    if counts != _EXPECTED_SCREEN:
        raise ValueError("unexpected Gold strata or control overlap")
    return {
        "scope": "ID_SCREENING_ONLY",
        "counts": counts,
        "ids_sha256": _id_sha(ids),
        "parent_changes_sha256": _id_sha(changed),
        "full_identity_verified": False,
        "write_allowed": False,
    }


def build_manifest(audit_runs: Path) -> dict[str, object]:
    """Check the original delivery and return an answer-free preparation record."""
    run = audit_runs / _RUN
    rev = run / "revision-02"
    hashes: dict[str, str] = {}

    def read(path: Path, digest: str) -> bytes:
        hashes[path.name] = digest
        return _verify(path.read_bytes(), path.name, digest)

    delivery = json.loads(read(rev / "delivery-v2.json", _DELIVERY_SHA))
    selection = json.loads(read(run / "selection.json", _SELECTION_SHA))
    files = delivery["files"]
    historical = delivery["archives"]["coordinator-v2.zip"]["members"]
    # Historical file digests only. Never open the coordinator archive or key.
    cohort = json.loads(
        read(run / "cohort.json", historical["evidence-v1/cohort.json"])
    )
    history = read(run / "history-9142.csv", historical["evidence-v1/history-9142.csv"])
    gold = json.loads(read(_EVIDENCE / "rf100-readiness.json", _GOLD_SHA))["chembl"][
        "gold"
    ]
    gold_rows = _index(read_csv_records(history)[1], gold["rows"])
    frame = set(gold_rows)
    if _id_sha(frame) != gold["sorted_target_id_lf_sha256"]:
        raise ValueError("RF-100 Gold frame mismatch")

    checks = json.loads(
        read(rev / "control-validation-v2.json", files["control-validation-v2.json"])
    )
    packet = read(rev / _REVIEWER_ZIP, files[_REVIEWER_ZIP])
    members = delivery["archives"][_REVIEWER_ZIP]["members"]
    raw = _review_csv(packet, members)
    cards = _blind_cards(
        raw, checks["blind_review"]["fields_blank"], selection["blind_ids"]
    )
    if not cards.keys() <= frame:
        raise ValueError("blind card outside Gold frame")
    owners = _index(
        read_csv_records(read(audit_runs / _OWNER, cohort["registry_sha"]))[1], 979
    )
    parents = _index(
        read_csv_records(read(_EVIDENCE / "rf005a-independent.csv", _PARENT_SHA))[1],
        685,
    )
    _match(cards, owners, owner=True)
    _match(cards, parents, owner=False)
    outside = cards.keys() - owners.keys() - parents.keys()
    if (
        _id_sha(set(owners)) != cohort["registry_ids"]
        or _id_sha(outside) != selection["controls_hash"]
    ):
        raise ValueError("registry or outside controls changed")
    return {
        "issue": 14809,
        "appendix_screen": _screen_appendix(
            read(audit_runs / _APPENDIX, _APPENDIX_SHA),
            read(run / "class-references.csv", _REFERENCES_SHA),
            gold_rows,
            set(owners),
            set(parents),
            outside,
        ),
        "release": "ChEMBL 37",
        "gold": gold,
        "delivery": delivery["version"],
        "reviewer_bundle": _REVIEWER_ZIP,
        "reviewer_protocol": "review-protocol-v2.md",
        "preparation_protocol": "RF-115-inputs-v2",
        "review_fields_required_blank": checks["blind_review"]["fields_blank"],
        "source_commit": delivery["diagnostic_main"],
        "input_sha256": hashes,
        "reviewer_members_sha256": members,
        "protocol_sha256": _sha(_PROTOCOL.read_bytes()),
        "blind_ids_sha256": _id_sha(set(cards)),
        "counts": {
            "owner": len(owners),
            "parent": len(parents),
            "overlap": len(owners.keys() & parents.keys()),
            "outside": len(outside),
        },
        "accepted_as_blank_input_only": sorted(cards),
        "rejected_inputs": [],
        "review_outstanding": "ALL_ACCEPTED_INPUTS",
        "independent_review": "PENDING",
        "freeze": "BLOCKED",
        "handoff_to_14617": False,
    }


def main(argv: list[str] | None = None) -> int:
    """Check or reproduce the versioned preparation manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-runs", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    expected = canonical_json_bytes(build_manifest(args.audit_runs))
    if args.write:
        atomic_write_bytes(_MANIFEST, expected, root=_ROOT)
    elif _MANIFEST.read_bytes() != expected:
        raise ValueError("RF-115 preparation manifest differs from original inputs")
    sys.stdout.write(
        "RF-115: 1536 blank inputs verified. Independent review pending. Freeze blocked.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
