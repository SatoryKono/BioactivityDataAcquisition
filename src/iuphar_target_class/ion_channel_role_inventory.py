"""TC-RF-208 inventory. Missing appendix inputs stay BLOCKED."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "reports/evidence/target-gold-v13"
REMAINING = EVIDENCE / "rf005c-remaining.csv"
REVIEWED = ROOT / "configs/reference/iuphar/v37-offline/reviewed-inputs.json"
APPENDIX_SHA_254 = "6a4df5ffd2b51a0d0bb6c9438038ff41063f369443fc76dce3f9037a070d1390"  # pragma: allowlist secret
GOLD_COHORT_SHA = "e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf"  # pragma: allowlist secret
REMAINING_SHA = "b3501210932cb87052b4f086ad3fe5c49e17f4bf86584382c6b0011baf6e9521"  # pragma: allowlist secret
REVIEWED_SHA = "5bfb31189afaaa500927c179951f103fb2ac5492594135e0ec986376b661a756"  # pragma: allowlist secret
REMAINING_ION_SHA = "3c56db5797513445258a11f8e8129c1231d52e46c3abb111d71c8a5b95e36313"  # pragma: allowlist secret
FRAGMENT = (
    "ALLPMLSSLFEHIGQHQFGEDLILEDVQVSCYRILTSLYALGTSKSIYVERQRSALGECLAAF"
    "AGAFPIAFLETHLDKHNIYSIYNTKSSRERAALNLPTNVEDVCPNIPSLEKLMEEIVELAES"
    "GIRYTQMPHVMEVILPMLCSYMSRWWEHGPENNPERAEMCCTALNSE"
)
FRAGMENT_SHA = "41c0927a006be69b82565da583742ed6a8dda74ff686a8e9d25ed2912ddaabd4"  # pragma: allowlist secret
RYR1_SHA = "71ef29c9464af2e72e0fb1135d3cf93bf4fce7cdc482eda9ebc30ae8afcaaa70"  # pragma: allowlist secret
DOG_RYR2_SHA = "81e163563be7b36ffacc6bf3e9b208fd7cb1655de8c5219a04c15ff7fc6e2e28"  # pragma: allowlist secret
TM_SPANS = ((4500, 4520), (4574, 4593), (4710, 4731), (4768, 4789), (4844, 4867))
CONTROLS = ("CHEMBL3288", "CHEMBL4020")
FASTA = {
    "P11716": EVIDENCE / "tc-rf-208-P11716.fasta",
    "Q8WN72": EVIDENCE / "tc-rf-208-Q8WN72.fasta",
    "A0A8I3MT21": EVIDENCE / "tc-rf-208-A0A8I3MT21.fasta",
}


def digest_ids(ids: set[str] | list[str]) -> str:
    """Hash sorted identifiers with a trailing LF after each key."""
    return hashlib.sha256(
        "".join(f"{key}\n" for key in sorted(ids)).encode()
    ).hexdigest()


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of a file after LF normalisation."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def sequence_sha256(sequence: str) -> str:
    """Hash an amino-acid sequence as UTF-8 without separators."""
    return hashlib.sha256(sequence.encode()).hexdigest()


def fasta_sequence(accession: str) -> str:
    """Read a pinned UniProt FASTA and return the amino-acid sequence."""
    lines = FASTA[accession].read_text(encoding="utf-8").splitlines()
    sequence = "".join(line.strip() for line in lines if not line.startswith(">"))
    if not sequence:
        raise ValueError(f"empty sequence: {accession}")
    return sequence


def remaining_ion_ids(path: Path = REMAINING) -> set[str]:
    """Return Ion Channel identifiers from the Gold v13 remainder table."""
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    ids = {row["target_id"] for row in rows if row["parent"] == "Ion Channel"}
    if len(ids) != sum(row["parent"] == "Ion Channel" for row in rows):
        raise ValueError("duplicate remaining Ion Channel identifier")
    return ids


def reviewed_row(target_id: str, path: Path = REVIEWED) -> dict[str, str]:
    """Load one reviewed-input identity. Official fields stay read-only."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    matches = [
        row for row in payload["local_classes"] if row["target_chembl_id"] == target_id
    ]
    if len(matches) != 1:
        raise ValueError(f"reviewed identity missing: {target_id}")
    row = matches[0]
    return {
        "target_id": target_id,
        "accession": row["primary_uniprot"],
        "taxon": row["taxon"],
        "effective_class": row["effective_class"],
    }


def fragment_span(full: str, fragment: str) -> tuple[int, int]:
    """Map a unique fragment onto a full sequence with 1-based bounds."""
    if full.count(fragment) != 1:
        raise ValueError("fragment alignment is not unique")
    start = full.find(fragment) + 1
    return start, start + len(fragment) - 1


def overlaps_predicted_tm(start: int, end: int) -> bool:
    """True when a span intersects a homology-predicted TM helix."""
    return any(not (end < left or start > right) for left, right in TM_SPANS)


def family_implies_class_change(family: str) -> bool:
    """Official family membership never authorises a class change."""
    if not family:
        raise ValueError("family is required")
    return False


def vgic_implies_mandatory_voltage(family: str) -> bool:
    """VGIC membership alone never proves mandatory voltage dependence."""
    return family_implies_class_change(family)


def auxiliary_transfers_pore(role: str) -> bool:
    """Complex membership does not transfer pore or gate function."""
    return role == "pore_forming"


def build_inventory(
    *,
    appendix_ids: set[str] | None = None,
    hydrolase_false_admits: int | None = None,
    independent_review: str = "NOT_RUN",
) -> dict[str, object]:
    """Build the TC-RF-208 status. Absent signed inputs keep BLOCKED."""
    if file_sha256(REMAINING) != REMAINING_SHA:
        raise ValueError("remaining table drift")
    if file_sha256(REVIEWED) != REVIEWED_SHA:
        raise ValueError("reviewed-inputs drift")
    remaining = remaining_ion_ids()
    remaining_sha = digest_ids(remaining)
    if len(remaining) != 93 or remaining_sha != REMAINING_ION_SHA:
        raise ValueError("remaining Ion Channel cohort drift")
    if not set(CONTROLS) <= remaining:
        raise ValueError("named RyR controls left the remainder table")
    ryr1 = reviewed_row("CHEMBL3288")
    ryr2 = reviewed_row("CHEMBL4020")
    ryr1_seq = fasta_sequence("P11716")
    fragment = fasta_sequence("Q8WN72")
    dog = fasta_sequence("A0A8I3MT21")
    if (
        sequence_sha256(ryr1_seq) != RYR1_SHA
        or len(ryr1_seq) != 5037
        or fragment != FRAGMENT
        or sequence_sha256(fragment) != FRAGMENT_SHA
        or len(fragment) != 172
        or sequence_sha256(dog) != DOG_RYR2_SHA
        or len(dog) != 4967
    ):
        raise ValueError("RyR sequence drift")
    start, end = fragment_span(dog, fragment)
    if (start, end) != (3100, 3271) or overlaps_predicted_tm(start, end):
        raise ValueError("fragment bounds drift")
    blockers = [
        "signed protocol A and the 83 Ion Channel list are absent",
        "Gold v13 parquet is absent, so effective_class 83 cannot be rebuilt",
        "#14635 is open, so the 83 Hydrolase substitutions are NOT_RUN",
        "independent reviewer markup is NOT_RUN",
    ]
    if appendix_ids is not None:
        raise ValueError("substituted 83-ID cohort rejected")
    if hydrolase_false_admits is not None:
        raise ValueError("Hydrolase substitution count cannot be invented")
    if independent_review != "NOT_RUN":
        raise ValueError("independent review cannot be self-asserted")
    return {
        "issue": 14655,
        "rule": "TC-RF-208",
        "status": "BLOCKED",
        "handoff_allowed": False,
        "registry_rows": [],
        "expected_registry_size": 83,
        "parent_change_proposals": 18,
        "class_preserving_proposals": 65,
        "appendix_sha_254": APPENDIX_SHA_254,
        "gold_cohort_sha": GOLD_COHORT_SHA,
        "remaining_ion_channel": {
            "count": len(remaining),
            "sha256": remaining_sha,
            "is_not_the_83": True,
        },
        "hydrolase_substitutions": {
            "status": "NOT_RUN",
            "expected": 83,
            "false_admits": None,
        },
        "independent_review": independent_review,
        "positive_control": "official VGIC label may stay with other activation",
        "negative_control": "auxiliary membership does not transfer pore or gates",
        "family_membership_changes_class": family_implies_class_change("VGIC"),
        "vgic_mandatory_voltage": vgic_implies_mandatory_voltage("VGIC"),
        "auxiliary_transfers_pore": auxiliary_transfers_pore("auxiliary_subunit"),
        "ryr_controls": {
            "group_size": 2,
            "expands_original_83": False,
            "CHEMBL3288": {
                **ryr1,
                "component_id": 5787,
                "paralog": "RYR1",
                "form": "full_length",
                "length": 5037,
                "sequence_sha256": RYR1_SHA,
                "source": "PMID:27662087",
                "source_object": "RyR1",
                "conclusion": "full-length rabbit RyR1 identity only",
            },
            "CHEMBL4020": {
                **ryr2,
                "component_id": 2339,
                "paralog": "RYR2",
                "form": "fragment",
                "length": 172,
                "sequence_sha256": FRAGMENT_SHA,
                "full_dog_ryr2": "A0A8I3MT21",
                "full_dog_length": 4967,
                "full_dog_sha256": DOG_RYR2_SHA,
                "fragment_start": 3100,
                "fragment_end": 3271,
                "overlaps_predicted_tm": False,
                "conductivity": "UNDETERMINED",
                "source": "UniProt:Q8WN72",
                "source_object": "172-residue dog RyR2 fragment",
                "conclusion": "fragment conductivity undetermined",
            },
        },
        "blockers": blockers,
        "production_cutover": "owner_decision_required",
        "target_subgroup": "optional",
    }
