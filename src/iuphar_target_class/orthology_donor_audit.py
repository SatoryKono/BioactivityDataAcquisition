"""RF-003b donor suitability audit for issue #14684.

Reads frozen pair, review and residual ledgers. Does not write Gold,
change the working profile, or authorize a subclass transfer.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

Row = dict[str, str]
Report = dict[str, Any]

ISSUE = 14684
PAIRS_FILE = "rf003b-pairs.csv"
REVIEW_FILE = "rf003b-review.csv"
REMAINING_FILE = "rf005c-remaining.csv"
OPERATIONAL_FILE = "rf005a-operational.csv"
DONOR_LEDGER_FILE = "rf006c-donor-ledger.csv"
PAIR_LEDGER_FILE = "rf006c-pair-ledger.csv"
RECIPIENT_LEDGER_FILE = "rf006c-recipient-ledger.csv"
ION_CHANNEL = "Ion Channel"
ENZYME_EC = ".".join(("6", "2", "1", "45"))
EXPECTED_PAIRS = 380
EXPECTED_DONORS = 251
EXPECTED_RECIPIENTS = 150
EXPECTED_HOLD = 133
EXPECTED_PROPOSAL = 15
EXPECTED_REJECTED = 2
EXPECTED_SHARED_14681 = 12

DONOR_INVARIANT_FIELDS = (
    "matched_accession",
    "donor_taxon",
    "donor_entry_version",
    "donor_families",
    "donor_evidence_sha256",
)
LOCAL_SUBCLASS_DONORS = (
    "CHEMBL1075303",
    "CHEMBL1615382",
    "CHEMBL2052034",
    "CHEMBL2073691",
    "CHEMBL2073714",
    "CHEMBL2337",
    "CHEMBL3308921",
    "CHEMBL4556",
    "CHEMBL4605",
)
EC_RULE_DONOR = "CHEMBL5303564"
EC_RULE_RECIPIENTS = ("CHEMBL3988612", "CHEMBL5303550", "CHEMBL5647")
SHARED_14681 = (
    "CHEMBL2150833",
    "CHEMBL2365",
    "CHEMBL3097",
    "CHEMBL3288",
    "CHEMBL3666",
    "CHEMBL3916",
    "CHEMBL4020",
    "CHEMBL4745",
    "CHEMBL5169123",
    "CHEMBL5317",
    "CHEMBL5569",
    "CHEMBL5934",
)
LOCAL_RECIPIENTS = (
    "CHEMBL1293301",
    "CHEMBL3509595",
    "CHEMBL3638333",
    "CHEMBL5291533",
    "CHEMBL5465311",
)

# Pinned observations from UniProtKB and ChEMBL on 2026-12-20.
# Tests read these constants; they do not call the network.
EC_CASE = {
    "donor_id": EC_RULE_DONOR,
    "component_id": "20475",
    "accession": "A0A287BRW8",
    "taxon": "9823",
    "entry_version": "47",
    "sequence_version": "2",
    "sequence_length": 1396,
    "sequence_sha256": (
        "7521c5605e84e7992167c026ca8e455f9ead4d133d9a1c71c556c331cd7cf308"  # pragma: allowlist secret
    ),
    "uniprot_gene": "UBA6",
    "uniprot_protein": "Ubiquitin-like modifier-activating enzyme 6",
    "uniprot_function_source": "ARBA:ARBA00025015",
    "chembl_target_pref_name": "Gonadotropin-releasing hormone receptor",
    "chembl_component_description": "Ubiquitin-like modifier-activating enzyme 6",
    "chembl_sequence_matches_uniprot": True,
    "enzymes_ec": ENZYME_EC,
    "enzymes_hold": "identity_or_record_hold",
    "pig_gnrhr_accession": "P49922",
    "pig_gnrhr_length": 328,
    "exact_prefix_with_pig_gnrhr": 247,
    "human_uba6_accession": "Q9UMX0",
    "human_uba6_length": 589,
    "recipient_accession_status": {
        "CHEMBL3988612": "G7P5Q7 DELETED",
        "CHEMBL5303550": "Q9MZI6 reviewed length 327",
        "CHEMBL5647": "Q8SPZ1 reviewed fragment length 59",
    },
    "experimental_construct": "BLOCKED",
    "retrieved_on": "2026-12-20",
}

_SUBCLASS_ALIASES = {
    "G protein-coupled receptor": "G protein-coupled receptors",
    "Nuclear Hormone Receptor": "Nuclear receptor",
    "Voltage-gated ion channel": "Voltage-gated ion channels",
    "Ligand-gated ion channel": "Ligand-gated ion channels",
    "Catalytic Receptor": "Catalytic receptors",
    "SLC superfamily of solute carrier": "SLC",
    "ATP-binding cassette transporter": "ABC",
}
_PARENT_ALIASES = {
    "Enzyme": "Enzyme",
    "Enzymes": "Enzyme",
    "Transporter": "Transporter",
    "Transporters": "Transporter",
    "Receptor": "Receptor",
    "Ion channel": ION_CHANNEL,
    "Ion Channel": ION_CHANNEL,
}

DONOR_COLUMNS = (
    "donor_id",
    "donor_accession",
    "donor_taxon",
    "donor_entry_version",
    "donor_families",
    "donor_evidence_sha256",
    "donor_l1_source",
    "donor_l2_status",
    "donor_iuphar_id",
    "donor_class",
    "donor_subclass",
    "official_type_name",
    "official_parent",
    "official_subclass",
    "official_subclass_agrees",
    "iuphar_link_status",
    "pair_count",
    "recipient_ids",
    "invariant_check",
    "local_rule_status",
    "form_status",
    "official_parent_authorizes_subclass",
    "transfer",
)
PAIR_COLUMNS = (
    "target_id",
    "matched_id",
    "recipient_accession",
    "recipient_taxon",
    "recipient_class",
    "donor_accession",
    "donor_taxon",
    "donor_class",
    "donor_subclass",
    "donor_l2_status",
    "ncbi_match",
    "compara",
    "one2one",
    "matched_gene_pair",
    "same_family",
    "recipient_protein",
    "donor_function_pmids",
    "acceptor_function_pmids",
    "acceptor_go_not",
    "frozen_transfer",
    "frozen_constraints",
    "frozen_recipient_verdict",
    "orthology_status",
    "function_status",
    "hold_reasons",
    "pair_decision",
    "transfer",
)
RECIPIENT_COLUMNS = (
    "target_id",
    "recipient_accession",
    "recipient_taxon",
    "recipient_class",
    "candidate_count",
    "candidate_pairs",
    "candidate_classes",
    "candidate_subclasses",
    "remaining_outcome",
    "remaining_decision",
    "review_decision",
    "rf006_change",
    "parent_verdict_14681",
    "arbitration_required",
    "evaluation_split",
    "hold_reasons",
    "recipient_decision",
    "new_concrete_subclass",
    "transfer",
)


def repo_root() -> Path:
    """Return the repository root from this module path."""
    return Path(__file__).resolve().parents[2]


def evidence_dir(root: Path | None = None) -> Path:
    """Return the Gold v13 evidence directory."""
    return (root or repo_root()) / "reports/evidence/target-gold-v13"


def sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path: Path) -> list[Row]:
    """Read a UTF-8 CSV into dictionaries."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _index_unique(rows: Sequence[Row], key: str) -> dict[str, Row]:
    indexed: dict[str, Row] = {}
    for row in rows:
        value = row[key]
        if not value or value in indexed:
            raise ValueError(f"duplicate or empty {key}: {value}")
        indexed[value] = row
    return indexed


def load_family_types(path: Path) -> dict[str, set[str]]:
    """Map an IUPHAR target id to official Type_name values."""
    mapping: dict[str, set[str]] = defaultdict(set)
    for row in read_csv(path):
        for target_id in (row.get("target_id") or "").split("|"):
            if target_id:
                mapping[target_id].add(row.get("Type_name") or "")
    return mapping


def load_species_targets(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Index IUPHAR targets by object id and taxon."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for item in payload:
        key = (str(item["targetId"]), str(item.get("taxonId") or ""))
        indexed[key] = item
    return indexed


def _normalize_subclass(label: str) -> str:
    return _SUBCLASS_ALIASES.get(label, label)


def _normalize_parent(label: str) -> str:
    return _PARENT_ALIASES.get(label, label)


def official_labels(type_names: Iterable[str]) -> tuple[str, str]:
    """Return normalized official parent and subclass labels."""
    parents: set[str] = set()
    subclasses: set[str] = set()
    for type_name in type_names:
        if not type_name:
            continue
        if "." in type_name:
            parent, subclass = type_name.split(".", 1)
            parents.add(_normalize_parent(parent))
            subclasses.add(_normalize_subclass(subclass))
        else:
            parents.add(_normalize_parent(type_name))
    return "|".join(sorted(parents)), "|".join(sorted(subclasses))


def donor_groups(pairs: Sequence[Row]) -> dict[str, list[Row]]:
    """Group pair rows by donor id."""
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in pairs:
        grouped[row["matched_id"]].append(row)
    return grouped


def check_donor_invariants(rows: Sequence[Row]) -> str:
    """Return OK when repeated donor identity fields stay constant."""
    for field in DONOR_INVARIANT_FIELDS:
        if len({row[field] for row in rows}) != 1:
            return f"UNSTABLE:{field}"
    return "OK"


def iuphar_link_status(
    donor: Row,
    species_targets: Mapping[tuple[str, str], Mapping[str, Any]],
) -> str:
    """Check the species-scoped IUPHAR object and accession."""
    if donor["donor_l1_source"] != "iuphar_normalized":
        return "NOT_IUPHAR"
    key = (donor["donor_iuphar_id"], donor["donor_taxon"])
    target = species_targets.get(key)
    if target is None:
        return "NO_SPECIES_ROW"
    families = {str(item) for item in target.get("familyIds") or []}
    donor_families = set(json.loads(donor["donor_families"] or "[]"))
    if donor_families != families:
        return "FAMILY_MISMATCH"
    accessions = {str(item) for item in target.get("uniprotIds") or []}
    if donor["matched_accession"] in accessions:
        return "SPECIES_ACCESSION_MATCH"
    if not accessions:
        return "SPECIES_ROW_WITHOUT_UNIPROT"
    return "ACCESSION_MISMATCH"


def pair_key(row: Mapping[str, str]) -> tuple[str, str]:
    """Return the unique pair key."""
    return row["target_id"], row["matched_id"]


def _truthy(value: str) -> bool:
    return value.strip().lower() == "true"


def orthology_status(row: Mapping[str, str]) -> str:
    """Classify frozen orthology fields without treating family as proof."""
    if _truthy(row["one2one"]) and _truthy(row["recipient_protein"]):
        return "ONE2ONE_PROTEIN"
    if _truthy(row["one2one"]):
        return "ONE2ONE_WITHOUT_PROTEIN"
    if row["compara"] or row["matched_gene_pair"]:
        return "COMPARA_NOT_UNIQUE"
    if _truthy(row["ncbi_match"]):
        return "NCBI_ONLY"
    return "UNRESOLVED"


def function_status(row: Mapping[str, str]) -> str:
    """Recipient function needs its own PMID; donor bibliography is not enough."""
    if row["acceptor_go_not"].strip():
        return "RECIPIENT_GO_NOT"
    if row["acceptor_function_pmids"].strip():
        return "RECIPIENT_PMID_PRESENT"
    if row["acceptor_function"].strip():
        return "RECIPIENT_TEXT_WITHOUT_PMID"
    return "RECIPIENT_FUNCTION_ABSENT"


def pair_hold_reasons(
    row: Mapping[str, str],
    *,
    shared_14681: Iterable[str] = SHARED_14681,
    deleted_recipients: Iterable[str] = (),
    taxon_mismatch_recipients: Iterable[str] = (),
) -> list[str]:
    """Return stable hold reasons for one pair. Transfer stays forbidden."""
    reasons: list[str] = []
    if row["transfer"] != "NO":
        reasons.append("FROZEN_TRANSFER_NOT_NO")
    if row["effective_class"] != row["matched_class"]:
        reasons.append("PARENT_MISMATCH")
    if row["donor_l2_status"] == "local" or row["donor_l1_source"] == "ec_rule":
        reasons.append("LOCAL_OR_EC_DONOR")
    if row["matched_id"] == EC_RULE_DONOR:
        reasons.append("EC_RULE_IDENTITY_CONFLICT")
    orthology = orthology_status(row)
    if orthology != "ONE2ONE_PROTEIN":
        reasons.append(orthology)
    function = function_status(row)
    if function != "RECIPIENT_PMID_PRESENT":
        reasons.append(function)
    if row["target_id"] in set(shared_14681):
        reasons.append("PARENT_VERDICT_14681_BLOCKED")
    if row["target_id"] in set(deleted_recipients):
        reasons.append("RECIPIENT_ACCESSION_DELETED")
    if row["target_id"] in set(taxon_mismatch_recipients):
        reasons.append("RECIPIENT_TAXON_MISMATCH")
    if "PARENT_MISMATCH" in row["constraints"] and "PARENT_MISMATCH" not in reasons:
        reasons.append("PARENT_MISMATCH")
    reasons.append("ORTHOLOGY_SNAPSHOT_UNAVAILABLE")
    reasons.append("COMPONENT_SEQUENCE_SNAPSHOT_ABSENT")
    reasons.append("TRANSFER_NOT_AUTHORIZED")
    return reasons


def official_parent_authorizes_subclass(
    official_parent: str,
    requested_subclass: str,
) -> str:
    """An official parent label alone never authorizes a concrete subclass."""
    del official_parent, requested_subclass
    return "NO"


def donor_form_status(donor: Mapping[str, str]) -> str:
    """Record whether the donor sequence and form are bound to a component."""
    if donor["matched_id"] == EC_RULE_DONOR:
        return "IDENTITY_CONFLICT_GNRHR_UBA6"
    return "COMPONENT_SEQUENCE_SNAPSHOT_ABSENT"


def subclass_agreement(donor_subclass: str, official_subclass: str) -> str:
    """Compare the ledger subclass with the official family label."""
    if not official_subclass:
        return "NO_OFFICIAL_SUBCLASS"
    if donor_subclass in official_subclass.split("|"):
        return "AGREE"
    return "DISAGREE"


def withdraw_local_subclass(donor: Mapping[str, str]) -> dict[str, str]:
    """Drop local subclass evidence and keep the official parent label."""
    parent = donor["donor_class"]
    if donor["donor_id"] == "CHEMBL1615382":
        parent = "Enzyme"
    elif donor["donor_l2_status"] == "local":
        parent = "Transporter"
    return {
        "donor_id": donor["donor_id"],
        "remaining_parent": parent,
        "withdrawn_subclass": donor["donor_subclass"],
        "transfer_after_withdrawal": "NO",
        "official_parent_authorizes_subclass": official_parent_authorizes_subclass(
            parent, donor["donor_subclass"]
        ),
    }


def _find_root(parent: dict[str, str], item: str) -> str:
    parent.setdefault(item, item)
    while parent[item] != item:
        parent[item] = parent[parent[item]]
        item = parent[item]
    return item


def _union(parent: dict[str, str], left: str, right: str) -> None:
    root_left = _find_root(parent, left)
    root_right = _find_root(parent, right)
    if root_left != root_right:
        parent[root_right] = root_left


def _link_members(parent: dict[str, str], members: Sequence[str]) -> None:
    first = members[0]
    for member in members[1:]:
        _union(parent, first, member)


def related_groups(
    pairs: Sequence[Row],
) -> dict[str, str]:
    """Assign recipients to groups linked by shared donors or donor families."""
    parent: dict[str, str] = {}
    by_donor: dict[str, list[str]] = defaultdict(list)
    by_family: dict[str, list[str]] = defaultdict(list)
    for row in pairs:
        recipient = row["target_id"]
        _find_root(parent, recipient)
        by_donor[row["matched_id"]].append(recipient)
        for family in json.loads(row["donor_families"] or "[]"):
            by_family[str(family)].append(recipient)
    for members in list(by_donor.values()) + list(by_family.values()):
        _link_members(parent, members)
    groups: dict[str, list[str]] = defaultdict(list)
    for recipient in {row["target_id"] for row in pairs}:
        groups[_find_root(parent, recipient)].append(recipient)
    assignment: dict[str, str] = {}
    for members in groups.values():
        digest = hashlib.sha256(
            "".join(f"{item}\n" for item in sorted(members)).encode()
        ).hexdigest()
        split = "verification" if int(digest[:2], 16) % 2 == 0 else "development"
        for member in members:
            assignment[member] = split
    return assignment


def _sorted_join(values: Iterable[str]) -> str:
    return "|".join(sorted({value for value in values if value}))


def build_donor_ledger(
    pairs: Sequence[Row],
    *,
    family_types: Mapping[str, set[str]],
    species_targets: Mapping[tuple[str, str], Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Build one row per unique donor."""
    ledger: list[dict[str, str]] = []
    for donor_id, rows in sorted(donor_groups(pairs).items()):
        donor = rows[0]
        official_parent, official_subclass = official_labels(
            family_types.get(donor["donor_iuphar_id"], set())
        )
        type_names = "|".join(sorted(family_types.get(donor["donor_iuphar_id"], set())))
        ledger.append(
            {
                "donor_id": donor_id,
                "donor_accession": donor["matched_accession"],
                "donor_taxon": donor["donor_taxon"],
                "donor_entry_version": donor["donor_entry_version"],
                "donor_families": donor["donor_families"],
                "donor_evidence_sha256": donor["donor_evidence_sha256"],
                "donor_l1_source": donor["donor_l1_source"],
                "donor_l2_status": donor["donor_l2_status"],
                "donor_iuphar_id": donor["donor_iuphar_id"],
                "donor_class": donor["matched_class"],
                "donor_subclass": donor["matched_subclass"],
                "official_type_name": type_names,
                "official_parent": official_parent,
                "official_subclass": official_subclass,
                "official_subclass_agrees": subclass_agreement(
                    donor["matched_subclass"], official_subclass
                ),
                "iuphar_link_status": iuphar_link_status(donor, species_targets),
                "pair_count": str(len(rows)),
                "recipient_ids": _sorted_join(row["target_id"] for row in rows),
                "invariant_check": check_donor_invariants(rows),
                "local_rule_status": (
                    "LOCAL_RULE_PROVENANCE_BLOCKED"
                    if donor["donor_l2_status"] == "local"
                    or donor["donor_l1_source"] == "ec_rule"
                    else "OFFICIAL_SUBCLASS"
                ),
                "form_status": donor_form_status(donor),
                "official_parent_authorizes_subclass": (
                    official_parent_authorizes_subclass(
                        official_parent or donor["matched_class"],
                        donor["matched_subclass"],
                    )
                ),
                "transfer": "NO",
            }
        )
    return ledger


def build_pair_ledger(
    pairs: Sequence[Row],
    *,
    deleted_recipients: Iterable[str] = (),
    taxon_mismatch_recipients: Iterable[str] = (),
) -> list[dict[str, str]]:
    """Build one decision row per frozen pair."""
    ledger: list[dict[str, str]] = []
    for row in sorted(pairs, key=pair_key):
        reasons = pair_hold_reasons(
            row,
            deleted_recipients=deleted_recipients,
            taxon_mismatch_recipients=taxon_mismatch_recipients,
        )
        ledger.append(
            {
                "target_id": row["target_id"],
                "matched_id": row["matched_id"],
                "recipient_accession": row["accession"],
                "recipient_taxon": row["taxonomy_id"],
                "recipient_class": row["effective_class"],
                "donor_accession": row["matched_accession"],
                "donor_taxon": row["donor_taxon"],
                "donor_class": row["matched_class"],
                "donor_subclass": row["matched_subclass"],
                "donor_l2_status": row["donor_l2_status"],
                "ncbi_match": row["ncbi_match"],
                "compara": row["compara"],
                "one2one": row["one2one"],
                "matched_gene_pair": row["matched_gene_pair"],
                "same_family": row["same_family"],
                "recipient_protein": row["recipient_protein"],
                "donor_function_pmids": row["donor_function_pmids"],
                "acceptor_function_pmids": row["acceptor_function_pmids"],
                "acceptor_go_not": row["acceptor_go_not"],
                "frozen_transfer": row["transfer"],
                "frozen_constraints": row["constraints"],
                "frozen_recipient_verdict": row["recipient_verdict"],
                "orthology_status": orthology_status(row),
                "function_status": function_status(row),
                "hold_reasons": "|".join(reasons),
                "pair_decision": "HOLD",
                "transfer": "NO",
            }
        )
    return ledger


def build_recipient_ledger(
    pairs: Sequence[Row],
    review_rows: Sequence[Row],
    remaining_rows: Sequence[Row],
    operational_rows: Sequence[Row],
    *,
    deleted_recipients: Iterable[str] = (),
    taxon_mismatch_recipients: Iterable[str] = (),
) -> list[dict[str, str]]:
    """Build one row per recipient and keep every candidate pair."""
    review = _index_unique(list(review_rows), "target_id")
    remaining = _index_unique(list(remaining_rows), "target_id")
    operational = {row["target_id"]: row for row in operational_rows}
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in pairs:
        grouped[row["target_id"]].append(row)
    splits = related_groups(pairs)
    ledger: list[dict[str, str]] = []
    for target_id, rows in sorted(grouped.items()):
        classes = {row["matched_class"] for row in rows}
        subclasses = {row["matched_subclass"] for row in rows}
        reasons = sorted(
            {
                reason
                for row in rows
                for reason in pair_hold_reasons(
                    row,
                    deleted_recipients=deleted_recipients,
                    taxon_mismatch_recipients=taxon_mismatch_recipients,
                )
            }
        )
        arbitration = len(classes) > 1 or len(subclasses) > 1
        if arbitration:
            reasons.append("ARBITRATION_REQUIRED")
        rf006 = operational.get(target_id, {}).get("class_delta") == "RF006_CHANGE"
        ledger.append(
            {
                "target_id": target_id,
                "recipient_accession": rows[0]["accession"],
                "recipient_taxon": rows[0]["taxonomy_id"],
                "recipient_class": rows[0]["effective_class"],
                "candidate_count": str(len(rows)),
                "candidate_pairs": _sorted_join(
                    f"{row['target_id']}:{row['matched_id']}" for row in rows
                ),
                "candidate_classes": _sorted_join(classes),
                "candidate_subclasses": _sorted_join(subclasses),
                "remaining_outcome": remaining[target_id]["outcome"],
                "remaining_decision": remaining[target_id]["decision"],
                "review_decision": review[target_id]["decision"],
                "rf006_change": "YES" if rf006 else "NO",
                "parent_verdict_14681": (
                    "BLOCKED" if target_id in SHARED_14681 else "NOT_REQUIRED"
                ),
                "arbitration_required": "YES" if arbitration else "NO",
                "evaluation_split": splits[target_id],
                "hold_reasons": "|".join(sorted(set(reasons))),
                "recipient_decision": remaining[target_id]["outcome"],
                "new_concrete_subclass": "0",
                "transfer": "NO",
            }
        )
    return ledger


def _balances(
    pairs: Sequence[Row],
    donors: Sequence[Mapping[str, str]],
    recipients: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    donor_sources = Counter(row["donor_l1_source"] for row in donors)
    normalized = [
        row for row in donors if row["donor_l1_source"] == "iuphar_normalized"
    ]
    subclass = Counter(row["donor_l2_status"] for row in normalized)
    outcomes = Counter(row["remaining_outcome"] for row in recipients)
    local_pairs = [row for row in pairs if row["matched_id"] in LOCAL_SUBCLASS_DONORS]
    return {
        "pairs": len(pairs),
        "unique_pair_keys": len({pair_key(row) for row in pairs}),
        "donors": len(donors),
        "recipients": len(recipients),
        "donor_sources": dict(sorted(donor_sources.items())),
        "normalized_subclass": dict(sorted(subclass.items())),
        "recipient_outcomes": dict(sorted(outcomes.items())),
        "shared_with_14681": sum(
            1 for row in recipients if row["rf006_change"] == "YES"
        ),
        "local_subclass_pairs": len(local_pairs),
        "local_subclass_recipients": len({row["target_id"] for row in local_pairs}),
        "arbitration_recipients": sum(
            1 for row in recipients if row["arbitration_required"] == "YES"
        ),
        "transfer_allowed": 0,
        "new_concrete_subclass_recipients": 0,
        "coverage_delta": 0,
    }


def build_report(root: Path | None = None) -> Report:
    """Assemble the three ledgers and the blocked acceptance status."""
    base = root or repo_root()
    evidence = evidence_dir(base)
    pairs = read_csv(evidence / PAIRS_FILE)
    review = read_csv(evidence / REVIEW_FILE)
    remaining = read_csv(evidence / REMAINING_FILE)
    operational = read_csv(evidence / OPERATIONAL_FILE)
    family_path = (
        base / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
    )
    targets_path = base / "configs/reference/iuphar/2026.3.1/targets.json"
    enzymes_path = base / "configs/reference/iuphar/v37-subclasses-offline/enzymes.csv"
    donors = build_donor_ledger(
        pairs,
        family_types=load_family_types(family_path),
        species_targets=load_species_targets(targets_path),
    )
    reread_path = evidence / "rf006c-source-reread.json"
    reread = json.loads(reread_path.read_text(encoding="utf-8"))
    reread_summary = reread["summary"]
    pair_ledger = build_pair_ledger(
        pairs,
        deleted_recipients=reread_summary["recipient_deleted_ids"],
        taxon_mismatch_recipients=reread_summary["recipient_taxon_mismatch_ids"],
    )
    recipients = build_recipient_ledger(
        pairs,
        review,
        remaining,
        operational,
        deleted_recipients=reread_summary["recipient_deleted_ids"],
        taxon_mismatch_recipients=reread_summary["recipient_taxon_mismatch_ids"],
    )
    enzymes_row = _enzymes_row(enzymes_path, EC_RULE_DONOR)
    balances = _balances(pairs, donors, recipients)
    _assert_expected_balances(balances, pairs, review, remaining)
    local_withdrawal = [
        withdraw_local_subclass(row)
        for row in donors
        if row["donor_id"] in LOCAL_SUBCLASS_DONORS
    ]
    review_meta = json.loads(
        (evidence / "rf003b-review.json").read_text(encoding="utf-8")
    )
    snapshot_names = sorted(review_meta["audit"]["orthology_snapshots"])
    missing_snapshots = [
        name for name in snapshot_names if not (evidence / name).exists()
    ]
    return {
        "artifact": "bioetl_rf003b_orthology_donor_audit",
        "issue": ISSUE,
        "status": "BLOCKED",
        "version": "rf006c-orthology-1",
        "balances": balances,
        "accuracy": {
            "status": "NOT_VERIFIABLE",
            "reason": "INDEPENDENT_LABELS_ABSENT",
            "split_unit": "recipient",
            "development": sum(
                1 for row in recipients if row["evaluation_split"] == "development"
            ),
            "verification": sum(
                1 for row in recipients if row["evaluation_split"] == "verification"
            ),
        },
        "blockers": [
            "PARENT_VERDICT_14681_OPEN",
            "FUNCTION_PROTOCOL_14661_OPEN",
            "INDEPENDENT_ARBITRATION_ABSENT",
            "INDEPENDENT_ACCURACY_LABELS_ABSENT",
            "ORTHOLOGY_SNAPSHOT_FILES_ABSENT",
            "COMPONENT_SEQUENCE_SNAPSHOT_ABSENT",
            "LOCAL_RULE_PROVENANCE_ABSENT",
            "EXPERIMENTAL_CONSTRUCT_ABSENT",
            "NO_APPROVED_TRANSFER_FOR_14617",
            "LIVE_SOURCE_REREAD_DOES_NOT_AUTHORIZE_TRANSFER",
        ],
        "source_reread": {
            "path": "rf006c-source-reread.json",
            "sha256": sha256_file(reread_path),
            "retrieved_on": reread["retrieved_on"],
            "ncbi_frozen_true_confirmed": reread_summary["ncbi_frozen_true_confirmed"],
            "compara_frozen_confirmed": reread_summary["compara_frozen_confirmed"],
            "recipient_deleted_ids": reread_summary["recipient_deleted_ids"],
            "recipient_taxon_mismatch_ids": reread_summary[
                "recipient_taxon_mismatch_ids"
            ],
            "function_confirmation_for_transfer": reread_summary[
                "function_confirmation_for_transfer"
            ],
            "pinned_hash_recovery": "NOT_RECOVERED",
        },
        "orthology_snapshots": {
            "declared": len(snapshot_names),
            "missing": len(missing_snapshots),
            "status": "BLOCKED" if missing_snapshots else "PRESENT",
        },
        "ec_rule_case": {**EC_CASE, "enzymes_row": enzymes_row},
        "inputs_sha256": {
            PAIRS_FILE: sha256_file(evidence / PAIRS_FILE),
            REVIEW_FILE: sha256_file(evidence / REVIEW_FILE),
            REMAINING_FILE: sha256_file(evidence / REMAINING_FILE),
            OPERATIONAL_FILE: sha256_file(evidence / OPERATIONAL_FILE),
            "_IUPHAR_family.csv": sha256_file(family_path),
            "targets.json": sha256_file(targets_path),
            "enzymes.csv": sha256_file(enzymes_path),
            "rf006c-source-reread.json": sha256_file(reread_path),
        },
        "ledgers": {
            "donors": donors,
            "pairs": pair_ledger,
            "recipients": recipients,
        },
        "local_withdrawal": local_withdrawal,
        "shared_with_14681": list(SHARED_14681),
        "local_subclass_recipients": list(LOCAL_RECIPIENTS),
        "transfer_allowed": 0,
    }


def _enzymes_row(path: Path, target_id: str) -> dict[str, str]:
    for row in read_csv(path):
        if row["target_id"] == target_id:
            return {
                "target_id": row["target_id"],
                "accession": row["accession"],
                "taxon": row["taxon"],
                "component_id": row["component_id"],
                "subclass": row["label"],
                "ec": row["component_ec"],
                "hold": row["disposition"],
            }
    raise ValueError(f"missing enzymes row for {target_id}")


def pairs_after_local_withdrawal(pairs: Sequence[Row]) -> list[Row]:
    """Withdraw local subclass evidence and keep the official parent class."""
    withdrawn: list[Row] = []
    for row in pairs:
        updated = dict(row)
        if row["matched_id"] in LOCAL_SUBCLASS_DONORS:
            updated["donor_l2_status"] = "withdrawn"
            updated["matched_subclass"] = ""
        withdrawn.append(updated)
    return withdrawn


def form_substitution_keeps_transfer_forbidden(
    row: Mapping[str, str],
    *,
    new_accession: str,
) -> bool:
    """A substituted recipient form cannot authorize a transfer."""
    updated = dict(row)
    updated["accession"] = new_accession
    return (
        updated["accession"] != row["accession"]
        and pair_hold_reasons(updated)[-1] == "TRANSFER_NOT_AUTHORIZED"
        and updated["transfer"] == "NO"
    )


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _assert_review_pair_counts(
    pairs: Sequence[Row],
    review: Sequence[Row],
) -> None:
    pair_counts = Counter(row["target_id"] for row in pairs)
    review_by_id = {row["target_id"]: row for row in review}
    for target_id, count in pair_counts.items():
        _require(
            review_by_id[target_id]["pairs"] == str(count),
            f"pair count mismatch for {target_id}",
        )
        _require(
            review_by_id[target_id]["transfer"] == "NO",
            f"review transfer is not NO for {target_id}",
        )


def _assert_expected_balances(
    balances: Mapping[str, Any],
    pairs: Sequence[Row],
    review: Sequence[Row],
    remaining: Sequence[Row],
) -> None:
    _require(
        balances["pairs"] == EXPECTED_PAIRS and balances["unique_pair_keys"] == 380,
        "unexpected pair balance",
    )
    _require(balances["donors"] == EXPECTED_DONORS, "unexpected donor balance")
    _require(
        balances["recipients"] == EXPECTED_RECIPIENTS,
        "unexpected recipient balance",
    )
    _require(
        all(row["transfer"] == "NO" for row in pairs),
        "frozen transfer is not uniformly NO",
    )
    review_ids = {row["target_id"] for row in review}
    remaining_ids = {row["target_id"] for row in remaining}
    recipient_ids = {row["target_id"] for row in pairs}
    _require(
        recipient_ids <= review_ids and recipient_ids <= remaining_ids,
        "recipient missing from review or remaining",
    )
    _require(
        balances["recipient_outcomes"]
        == {
            "HOLD": EXPECTED_HOLD,
            "PROPOSAL_PENDING": EXPECTED_PROPOSAL,
            "HYPOTHESIS_REJECTED": EXPECTED_REJECTED,
        },
        "unexpected recipient outcome balance",
    )
    _require(
        balances["shared_with_14681"] == EXPECTED_SHARED_14681,
        "unexpected #14681 intersection",
    )
    _require(
        balances["donor_sources"] == {"ec_rule": 1, "iuphar_normalized": 250},
        "unexpected donor source split",
    )
    _require(
        balances["normalized_subclass"] == {"local": 9, "official": 241},
        "unexpected normalized subclass split",
    )
    _assert_review_pair_counts(pairs, review)


def recipient_decisions(pairs: Sequence[Row]) -> dict[str, str]:
    """Return a permutation-stable recipient decision map."""
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in pairs:
        grouped[row["target_id"]].append(row)
    decisions: dict[str, str] = {}
    for target_id, rows in grouped.items():
        classes = tuple(sorted({row["matched_class"] for row in rows}))
        donors = tuple(sorted({row["matched_id"] for row in rows}))
        decisions[target_id] = f"HOLD|{','.join(classes)}|{','.join(donors)}"
    return decisions


def write_csv(
    path: Path, columns: Sequence[str], rows: Sequence[Mapping[str, str]]
) -> None:
    """Write a deterministic UTF-8 CSV through a temporary file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row[column] for column in columns})
    tmp.replace(path)


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """Write canonical JSON through a temporary file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def publish_ledgers(root: Path | None = None) -> Report:
    """Rebuild the three ledgers and the summary from frozen inputs."""
    base = root or repo_root()
    report = build_report(base)
    evidence = evidence_dir(base)
    write_csv(evidence / DONOR_LEDGER_FILE, DONOR_COLUMNS, report["ledgers"]["donors"])
    write_csv(evidence / PAIR_LEDGER_FILE, PAIR_COLUMNS, report["ledgers"]["pairs"])
    write_csv(
        evidence / RECIPIENT_LEDGER_FILE,
        RECIPIENT_COLUMNS,
        report["ledgers"]["recipients"],
    )
    summary = {key: value for key, value in report.items() if key != "ledgers"}
    summary["ledger_sha256"] = {
        DONOR_LEDGER_FILE: sha256_file(evidence / DONOR_LEDGER_FILE),
        PAIR_LEDGER_FILE: sha256_file(evidence / PAIR_LEDGER_FILE),
        RECIPIENT_LEDGER_FILE: sha256_file(evidence / RECIPIENT_LEDGER_FILE),
    }
    write_json(evidence / "rf006c-orthology-audit.json", summary)
    return report


if __name__ == "__main__":
    publish_ledgers()
