"""Build the versioned ChEMBL37 hierarchy mapping from verified source records."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import zstandard

_ANCHORS = {
    6: ("Enzyme", "Kinase"),
    10: ("Enzyme", "Oxidoreductase"),
    643: ("Enzyme", "Transferase"),
    644: ("Enzyme", "Isomerase"),
    645: ("Enzyme", "Ligase"),
    646: ("Enzyme", "Hydrolase"),
    648: ("Enzyme", "Lyase"),
    1028: ("Enzyme", "Hydrolase"),
    1030: ("Enzyme", "Hydrolase"),
    1031: ("Enzyme", "Oxidoreductase"),
    1034: ("Enzyme", "Hydrolase"),
    129: ("Enzyme", "Regulatory enzyme subunit"),
    154: ("Enzyme", "Regulatory enzyme subunit"),
    619: ("Receptor", "G protein-coupled receptors"),
    620: ("Receptor", "G protein-coupled receptors"),
    1020: ("Receptor", "G protein-coupled receptors"),
    1021: ("Receptor", "G protein-coupled receptors"),
    1022: ("Receptor", "G protein-coupled receptors"),
    670: ("Ion Channel", "Other ion channels"),
    1019: ("Ion Channel", "Voltage-gated ion channels"),
    1024: ("Ion Channel", "Ligand-gated ion channels"),
    689: ("Transporter", "SLC"),
    1098: ("Transporter", "P-type ATPases"),
    1104: ("Transporter", "ABC"),
    1096: ("Transporter", "F-type ATPases"),
    1235: ("Transporter", "V-type ATPases"),
    857: ("Other Protein Target", "Acylated lysine reader proteins"),
}
_HOLD = {
    1033: "requires_official_nuclear_membership",
    601: "unclassified",
    748: "ABC_E_no_direct_transport",
    749: "ABC_F_no_direct_transport",
    825: "auxiliary_roles_require_direct_evidence",
    1090: "inhibitor_requires_role_review",
    787: "pore_forming_toxin_requires_direct_evidence",
    **dict.fromkeys((92, 93, 116, 120), "regulatory_protease_requires_role_review"),
}


def _assignment(nodes, key):
    current = key
    while current is not None:
        row = nodes[current]
        if row["replaced_by"] is not None:
            return None, None, "replaced_class"
        if current in _HOLD:
            return None, None, _HOLD[current]
        if current in _ANCHORS:
            return current, _ANCHORS[current], "mapped_candidate"
        current = row["parent_id"]
    return None, None, "no_reviewed_mapping"


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def build(snapshot, bronze):
    raw = snapshot.read_bytes()
    doc = json.loads(raw)
    assert doc["source_release"] == "ChEMBL_37"
    nodes = {r["protein_class_id"]: r for r in doc["protein_classifications"]}
    assert len(nodes) == 905 == doc["page_meta"]["total_count"]
    cached = {}
    files = {}
    for file in sorted(bronze.rglob("*.zst")):
        files[file.name] = _digest(file.read_bytes())
        with (
            file.open("rb") as source,
            zstandard.ZstdDecompressor().stream_reader(source) as stream,
        ):
            for line in stream.read().splitlines():
                row = json.loads(line)
                cached[row["protein_class_id"]] = row
    assert cached == nodes
    result = {}
    for key, row in sorted(nodes.items()):
        anchor, assignment, status = _assignment(nodes, key)
        result[str(key)] = {
            "id": key,
            "name": row["pref_name"],
            "level": row["class_level"],
            "parent_id": row["parent_id"],
            "anchor_id": anchor,
            "assignment": assignment,
            "status": status,
        }
    return {
        "version": "rf005-chembl-protein-class-v1",
        "release": "ChEMBL_37",
        "source_url": "https://www.ebi.ac.uk/chembl/api/data/protein_classification?format=json&limit=1000",
        "source_snapshot_sha256": _digest(raw),
        "cache_files_sha256": files,
        "source_count": len(nodes),
        "nodes": result,
    }


if __name__ == "__main__":
    result = build(Path(sys.argv[1]), Path(sys.argv[2]))
    raw = (
        json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode()
    with Path(sys.argv[3]).open("xb") as stream:
        stream.write(raw)
    print(_digest(raw))
