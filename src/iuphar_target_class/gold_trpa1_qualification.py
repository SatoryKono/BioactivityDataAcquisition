"""Reproduce the scoped, class-only TRPA1 review from pinned public records."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from dataclasses import asdict
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from .gold_family_policy import GoldFamilyApproval
from .gold_subject_qualification import _decision
from .stage0.io import canonical_json_bytes

ROOT = Path(__file__).resolve().parents[2]
SUBJECT = ROOT / "data/iuphar_target_class/gold-qualification"
RELEASE = ROOT / "configs/reference/iuphar/2026.3.1"
SOURCE_SHA = "7c74afa4e30182c0d3fbc22db3389eca088ef644defd628f9ff6e32ec79d8c56"  # pragma: allowlist secret
INPUT_SHA = "5cb1f4c3e8af35d10871e5852031e4507052ef712aa3bcdb3d984d67d9752b69"  # pragma: allowlist secret
BASE_SHA = "d5c9be10face06e9aa339c8185a97491764bc13fe7a268c3ac0e341757c666ba"  # pragma: allowlist secret
PAPER = "https://pubmed.ncbi.nlm.nih.gov/22319196/"
TARGET = "CHEMBL6066835"
ACCESSION = "A0A1D5QMT1"


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def pinned(path: Path, digest: str) -> bytes:
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, f"Changed evidence: {path.name}")
    return raw


def class_evidence(source_archive: Path) -> tuple[GoldFamilyApproval, dict]:
    """Check source identities and the entire channel region, including the pore."""
    with ZipFile(io.BytesIO(pinned(source_archive, SOURCE_SHA))) as archive:
        chembl = json.loads(archive.read("chembl.json"))
        uniprot = json.loads(archive.read("uniprot.json"))
        interpro = json.loads(archive.read("interpro.json"))
        ref = ElementTree.fromstring(archive.read("refseq.xml")).find("GBSeq")
    require(ref is not None, "Missing experimental reference record")
    require(
        chembl["component_id"] == 23745
        and chembl["component_type"] == "PROTEIN"
        and {"target_chembl_id": TARGET} in chembl["targets"]
        and chembl["accession"] == uniprot["primaryAccession"] == ACCESSION
        and chembl["tax_id"] == uniprot["organism"]["taxonId"] == 9544
        and uniprot["genes"][0]["geneName"]["value"] == "TRPA1"
        and any(
            x["component_synonym"] == "TRPA1" and x["syn_type"] == "GENE_SYMBOL"
            for x in chembl["target_component_synonyms"]
        )
        and ref.findtext("GBSeq_organism") == "Macaca mulatta"
        and ref.findtext("GBSeq_accession-version") == "XP_001083172.1",
        "TRPA1 component, gene, taxon or construct reference mismatch",
    )
    sequence = uniprot["sequence"]["value"]
    construct = ref.findtext("GBSeq_sequence", "").upper()
    require(chembl["sequence"] == sequence, "Different ChEMBL/UniProt sequences")
    offset = len(sequence) - len(construct)
    require(offset == 25, "Unexpected construct alignment")
    changes = [
        (i + offset + 1, aa, sequence[i + offset])
        for i, aa in enumerate(construct)
        if aa != sequence[i + offset]
    ]
    require(changes == [(122, "Y", "C")], "Unexpected construct differences")

    def span(feature: dict) -> tuple[int, int]:
        return feature["location"]["start"]["value"], feature["location"]["end"][
            "value"
        ]

    domains = [
        span(f)
        for f in uniprot["features"]
        if f["type"] == "Domain" and f["description"] == "Ion transport"
    ]
    helices = [span(f) for f in uniprot["features"] if f["type"] == "Transmembrane"]
    interpro_domains = [
        (f["start"], f["end"])
        for e in interpro["results"]
        if e["metadata"]["accession"] == "IPR005821"
        for p in e["proteins"]
        if p["accession"].upper() == ACCESSION
        for loc in p["entry_protein_locations"]
        for f in loc["fragments"]
    ]
    require(
        domains == interpro_domains == [(770, 996)] and len(helices) == 6,
        "Channel architecture is not supported by the pinned records",
    )
    start = min(x[0] for x in domains + helices)
    end = max(x[1] for x in domains + helices)
    require(
        sequence[start - 1 : end] == construct[start - 1 - offset : end - offset],
        "The membrane and ion transport region must be identical",
    )
    approval = GoldFamilyApproval(
        TARGET, "9544", ACCESSION, "23745", "TRP", "Ion Channel", INPUT_SHA, PAPER
    )
    return approval, {
        "scope": "functional class only",
        "paper": PAPER,
        "article_refseq": "XP_001083172",
        "refseq_at_publication": "XP_001083172.1",
        "source_archive_sha256": SOURCE_SHA,
        "sequence_identity_to_experimental_construct_confirmed": False,
        "chembl_uniprot_sequence_sha256": hashlib.sha256(sequence.encode()).hexdigest(),
        "refseq_sequence_sha256": hashlib.sha256(construct.encode()).hexdigest(),
        "chembl_uniprot_length": len(sequence),
        "refseq_length": len(construct),
        "added_n_terminal_residues": offset,
        "substitutions_in_uniprot_coordinates": changes,
        "ion_transport_domain": domains[0],
        "transmembrane_segments": helices,
        "identical_channel_region": [start, end],
    }


def release_files() -> dict[Path, bytes]:
    """Replay the new adjudication and extend the immutable v3 registry by one."""
    approval, evidence = class_evidence(SUBJECT / "trpa1/source-records.zip")
    old = json.loads(pinned(RELEASE / "gold-family-approvals-v3.json", BASE_SHA))
    subject = SUBJECT / "13798"
    policy = json.loads((subject / "policy.json").read_bytes())
    cases = map(json.loads, (subject / "observations.jsonl").read_bytes().splitlines())
    (case,) = (c for c in cases if c["target_id"] == TARGET)
    require(
        _decision(case, policy)["reason"] == "experimental_sequence_not_bound",
        "The historical decision changed",
    )
    result = _decision(case, policy, class_evidence=approval)
    require(
        result["status"] == "qualified"
        and result["independent_class"] == "Ion Channel"
        and result["reason"] == "qualified_channel_domain_same_gene_and_taxon",
        "The reviewed domain does not qualify the projected input",
    )
    require(
        all(row["target_id"] != TARGET for row in old["approved"]), "Duplicate approval"
    )
    old["approved"].append(asdict(approval))
    old["approved"].sort(key=lambda row: (row["target_id"], row["rule_id"]))
    return {
        RELEASE / "gold-family-approvals-v3.1.json": canonical_json_bytes(old),
        SUBJECT / "trpa1/class-evidence.json": canonical_json_bytes(
            {**evidence, "decision": result, "approval": asdict(approval)}
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update", action="store_true", help="Write the reproducible release data"
    )
    args = parser.parse_args()
    for path, content in release_files().items():
        if args.update:
            path.write_bytes(content)
        else:
            require(content == path.read_bytes(), f"Stale release data: {path.name}")


if __name__ == "__main__":
    main()
