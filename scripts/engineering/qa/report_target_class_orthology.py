"""Cross-species donor, pair and recipient ledgers for #14684.

The shared generator ``scripts.engineering.qa.report_target_class_stream_c_audit``
writes the base orthology registry (scope ``c3``). This module reuses that
base unchanged and extends it with three linked ledgers:

* donors - one row per unique ``matched_id`` (251);
* pairs - one row per ``(target_id, matched_id)`` (380) with a verdict;
* recipients - one row per unique ``target_id`` (150).

Every public function is pure. The module never mutates Delta, never rewrites
the official IUPHAR fields and never grants write authority: ``HOLD``,
``PROHIBITED`` and ``ARBITRATION`` are review outcomes, not transfers.
A classification carried over by orthology stays a locally derived
classification with explicit evidence provenance.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

ARTIFACT = "rf006c-orthology-registry"
EVIDENCE_RELATIVE = Path("reports/evidence/target-gold-v13")
FAMILY_TABLE_RELATIVE = Path(
    "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
)

EXPECTED_PAIRS = 380
EXPECTED_DONORS = 251
EXPECTED_RECIPIENTS = 150
EXPECTED_DONOR_SOURCES = {"iuphar_normalized": 250, "ec_rule": 1}
EXPECTED_DONOR_SUBCLASS = {"official": 241, "local": 9}
EXPECTED_RECIPIENT_OUTCOMES = {
    "HOLD": 133,
    "PROPOSAL_PENDING": 15,
    "HYPOTHESIS_REJECTED": 2,
}
EXPECTED_LOCAL_PAIRS = 9
EXPECTED_LOCAL_RECIPIENTS = 5
EXPECTED_SHARED_14681 = 12
EXPECTED_ARBITRATION = 3
EXPECTED_OFFICIAL_DONORS = 241

EC_RULE_DONOR = "CHEMBL5303564"
EC_RULE_RECIPIENTS = ("CHEMBL3988612", "CHEMBL5303550", "CHEMBL5647")
NAME_ONLY_NAME = "Uncharacterized protein"
LOCAL_SUBCLASS_LABELS = ("SLC", "Transferase")

VERDICT_NAME_ONLY = "HOLD_NAME_ONLY_BASIS"
VERDICT_IDENTITY = "HOLD_DONOR_IDENTITY_UNRESOLVED"
VERDICT_CLASS_CONFLICT = "HOLD_DONOR_CLASS_CONFLICT"
VERDICT_LOCAL_SUBCLASS = "HOLD_LOCAL_SUBCLASS_UNRESOLVED"
VERDICT_PARALOGUE = "HOLD_PARALOGUE_AMBIGUITY"
VERDICT_ORTHOLOGY = "HOLD_ORTHOLOGY_NOT_UNIQUE"
VERDICT_FUNCTION = "HOLD_FUNCTION_UNCONFIRMED"
VERDICT_FORM = "HOLD_FORM_NOT_CONFIRMED"
VERDICT_ELIGIBLE = "ELIGIBLE_FOR_ORTHOLOGY_REVIEW"

# Local working-subclass provenance for the donors whose subclass is local.
LOCAL_RULES: dict[str, dict[str, str]] = {
    "SLC": {
        "rule_id": "rf107_slc",
        "rule_version": "rf107-transporter-ion-channel-decisions.csv@rf107_slc",
        "rule_scope": (
            "exact component (accession, component_id, taxon, form); the donor "
            "row itself is not an addressable row of that table"
        ),
        "evidence_status": "DONOR_ROW_ABSENT",
    },
    "Transferase": {
        "rule_id": "enzyme-ec-subclasses-1.2.0",
        "rule_version": "enzyme-ec-subclasses-1.2.0",
        "rule_scope": (
            "EC category 2 (Transferases) resolved to the working subclass "
            "Transferase; the donor row carries no EC record"
        ),
        "evidence_status": "DONOR_ROW_ABSENT",
    },
}

Row = Mapping[str, str]


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _pmids(value: object) -> tuple[str, ...]:
    return tuple(part for part in _text(value).split("|") if part)


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [dict(row) for row in csv.DictReader(stream)]


def _write_csv(
    path: Path, fieldnames: Sequence[str], rows: Iterable[Mapping[str, str]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(fieldnames), lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
    path.write_bytes((text + "\n").encode("utf-8"))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_family_table(path: Path) -> dict[str, dict[str, str]]:
    """Read the tracked GtoPdb family table; an absent table stays empty."""
    if not path.exists():
        return {}
    return {row["family_id"]: row for row in _read_csv(path)}


def _family_key(family_id: str, families: Mapping[str, Mapping[str, str]]) -> str:
    """Resolve the tracked family key; the ledger drops the zero padding."""
    if family_id in families:
        return family_id
    padded = family_id.zfill(4)
    return padded if padded in families else family_id


def family_chain(
    family_id: str, families: Mapping[str, Mapping[str, str]]
) -> list[str]:
    """Return the official family chain of one family, leaf first."""
    chain: list[str] = []
    current = _family_key(family_id, families)
    seen: set[str] = set()
    while current and current in families and current not in seen:
        seen.add(current)
        row = families[current]
        chain.append(_text(row.get("family_name")))
        current = _text(row.get("parent_family_id"))
    return chain


def donor_family_ids(donor: Row) -> list[str]:
    """Return the official GtoPdb family identifiers of one donor."""
    raw = _text(donor.get("donor_families"))
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def official_label(donor: Row, families: Mapping[str, Mapping[str, str]]) -> str:
    """Return the official label left after the local subclass is removed."""
    chain: list[str] = []
    for family_id in donor_family_ids(donor):
        chain.extend(family_chain(family_id, families))
    return " > ".join(dict.fromkeys(chain))


def official_resolves_local_subclass(
    donor: Row, families: Mapping[str, Mapping[str, str]]
) -> bool:
    """Report whether the official label alone carries the local subclass."""
    label = official_label(donor, families)
    local = _text(donor.get("matched_subclass"))
    return bool(local) and label == local


def _orthology_type(pair: Row) -> str:
    compara = _text(pair.get("compara"))
    one2one = _text(pair.get("one2one"))
    if compara == "ortholog_one2one":
        return "ONE2ONE" if one2one == "True" else "ONE2ONE_CLAIMED_NOT_UNIQUE"
    if compara == "ortholog_many2many":
        return "MANY2MANY"
    if compara == "ortholog_one2many":
        return "ONE2MANY"
    return "UNCONFIRMED"


def _function_conservation(donor_pmids: Sequence[str], acceptor: Sequence[str]) -> str:
    if donor_pmids and acceptor:
        return "BOTH_SIDES"
    if donor_pmids:
        return "DONOR_ONLY"
    if acceptor:
        return "ACCEPTOR_ONLY"
    return "NONE"


def _identity_state(pair: Row) -> str:
    if _text(pair.get("matched_status")) != "resolved":
        return "UNRESOLVED"
    if _text(pair.get("donor_l1_source")) == "ec_rule" and not _text(
        pair.get("donor_iuphar_id")
    ):
        return "NO_PROVIDER_ANCHOR"
    return "RESOLVED"


def _chain_form(donor_family: str, recipient_family: str) -> str:
    if donor_family and recipient_family:
        return (
            "FAMILY_EQUAL" if donor_family == recipient_family else "FAMILY_DIVERGENT"
        )
    if not donor_family and not recipient_family:
        return "FAMILY_UNKNOWN"
    return "FAMILY_PARTIAL"


def classify_pair(
    pair: Row,
    *,
    recipient_class: str,
    recipient_family: str,
    alternative_donors: int,
    recipient_decision: str = "",
) -> dict[str, str]:
    """Derive the evidence axes and the individual verdict of one pair."""
    donor_pmids = _pmids(pair.get("donor_function_pmids"))
    acceptor_pmids = _pmids(pair.get("acceptor_function_pmids"))
    orthology = _orthology_type(pair)
    identity = _identity_state(pair)
    donor_class = _text(pair.get("matched_class"))
    class_agreement = "AGREE" if donor_class == recipient_class else "MISMATCH"
    function = _function_conservation(donor_pmids, acceptor_pmids)
    chain_form = _chain_form(_text(pair.get("same_family")), recipient_family)
    donor_taxon = _text(pair.get("donor_taxon"))
    recipient_taxon = _text(pair.get("taxonomy_id"))
    taxonomic = "SAME_TAXON" if donor_taxon == recipient_taxon else "CROSS_SPECIES"
    local_subclass = _text(pair.get("donor_l2_status")) == "local"
    paralogue = (
        "PARALOGUE_RISK"
        if orthology in {"MANY2MANY", "ONE2MANY"}
        else ("ALTERNATIVE_DONORS" if alternative_donors else "NONE")
    )
    name_only = NAME_ONLY_NAME in {
        _text(pair.get("name")),
        _text(pair.get("donor_function")),
    }
    if name_only:
        verdict = VERDICT_NAME_ONLY
    elif identity != "RESOLVED":
        verdict = VERDICT_IDENTITY
    elif class_agreement == "MISMATCH":
        verdict = VERDICT_CLASS_CONFLICT
    elif local_subclass:
        verdict = VERDICT_LOCAL_SUBCLASS
    elif paralogue == "PARALOGUE_RISK":
        verdict = VERDICT_PARALOGUE
    elif orthology != "ONE2ONE":
        verdict = VERDICT_ORTHOLOGY
    elif function != "BOTH_SIDES":
        verdict = VERDICT_FUNCTION
    elif chain_form != "FAMILY_EQUAL":
        verdict = VERDICT_FORM
    else:
        verdict = VERDICT_ELIGIBLE
    sources = set(donor_pmids) | set(acceptor_pmids)
    return {
        "orthology_type": orthology,
        "taxonomic_agreement": taxonomic,
        "function_conservation": function,
        "chain_form_agreement": chain_form,
        "class_agreement": class_agreement,
        "identity_state": identity,
        "subclass_provenance": "|".join(
            (
                _text(pair.get("donor_l1_source")),
                _text(pair.get("donor_l2_status")),
                _text(pair.get("matched_subclass")),
            )
        ),
        "paralogue_presence": paralogue,
        "independent_source_count": str(len(sources)),
        "donor_pmids": "|".join(donor_pmids),
        "acceptor_pmids": "|".join(acceptor_pmids),
        "pair_verdict": verdict,
        "transfer_decision": "PROHIBITED",
        "transfer_reason": (
            verdict
            if verdict != VERDICT_ELIGIBLE
            else f"RECIPIENT_DECISION_{recipient_decision or 'PENDING'}"
        ),
    }


def donor_ledger(
    pairs: Sequence[Row], families: Mapping[str, Mapping[str, str]]
) -> list[dict[str, str]]:
    """Build one donor row per unique donor with the invariant checks."""
    grouped: dict[str, list[Row]] = defaultdict(list)
    for pair in pairs:
        grouped[_text(pair.get("matched_id"))].append(pair)
    rows: list[dict[str, str]] = []
    for donor_id in sorted(grouped):
        donor_pairs = grouped[donor_id]
        first = donor_pairs[0]
        invariants = (
            "matched_accession",
            "donor_taxon",
            "donor_kb_taxon",
            "donor_entry_version",
            "donor_families",
            "donor_evidence_sha256",
            "donor_iuphar_id",
            "donor_l1_source",
            "donor_l2_status",
        )
        drift = sorted(
            name
            for name in invariants
            if len({_text(pair.get(name)) for pair in donor_pairs}) != 1
        )
        label = official_label(first, families)
        local_label = _text(first.get("matched_subclass"))
        rule = LOCAL_RULES.get(local_label) if local_label else None
        rows.append(
            {
                "donor_id": donor_id,
                "donor_class": _text(first.get("matched_class")),
                "donor_subclass": local_label,
                "donor_status": _text(first.get("matched_status")),
                "donor_l1_source": _text(first.get("donor_l1_source")),
                "donor_l2_status": _text(first.get("donor_l2_status")),
                "donor_iuphar_id": _text(first.get("donor_iuphar_id")),
                "donor_families": _text(first.get("donor_families")),
                "donor_official_label": label,
                "donor_official_resolves_local_subclass": (
                    "YES" if official_resolves_local_subclass(first, families) else "NO"
                ),
                "donor_accession": _text(first.get("matched_accession")),
                "donor_taxon": _text(first.get("donor_taxon")),
                "donor_kb_taxon": _text(first.get("donor_kb_taxon")),
                "donor_entry_version": _text(first.get("donor_entry_version")),
                "donor_evidence_sha256": _text(first.get("donor_evidence_sha256")),
                "donor_function": _text(first.get("donor_function")),
                "donor_function_pmids": _text(first.get("donor_function_pmids")),
                "local_rule_id": rule["rule_id"] if rule else "",
                "local_rule_version": rule["rule_version"] if rule else "",
                "local_rule_scope": rule["rule_scope"] if rule else "",
                "local_evidence_status": (
                    rule["evidence_status"]
                    if rule
                    else (
                        "LOCAL_WITHOUT_ADDRESSABLE_RULE"
                        if _text(first.get("donor_l2_status")) == "local"
                        else "OFFICIAL_SUBCLASS"
                    )
                ),
                "pair_count": str(len(donor_pairs)),
                "recipient_count": str(
                    len({_text(pair.get("target_id")) for pair in donor_pairs})
                ),
                "recipient_ids": "|".join(
                    sorted({_text(pair.get("target_id")) for pair in donor_pairs})
                ),
                "invariant_check": "OK" if not drift else "DRIFT:" + ",".join(drift),
            }
        )
    return rows


def pair_ledger(
    pairs: Sequence[Row],
    review: Mapping[str, Row],
    families: Mapping[str, Mapping[str, str]],
) -> list[dict[str, str]]:
    """Build one pair row per unique pair with the individual verdict."""
    donors_by_recipient: dict[str, set[str]] = defaultdict(set)
    for pair in pairs:
        donors_by_recipient[_text(pair.get("target_id"))].add(
            _text(pair.get("matched_id"))
        )
    rows: list[dict[str, str]] = []
    for pair in pairs:
        target_id = _text(pair.get("target_id"))
        donor_id = _text(pair.get("matched_id"))
        recipient = review.get(target_id, {})
        alternatives = sorted(donors_by_recipient[target_id] - {donor_id})
        derived = classify_pair(
            pair,
            recipient_class=_text(recipient.get("target_class")),
            recipient_family=_text(recipient.get("uniprot_family")),
            alternative_donors=len(alternatives),
            recipient_decision=_text(recipient.get("decision")),
        )
        rows.append(
            {
                "target_id": target_id,
                "matched_id": donor_id,
                "recipient_name": _text(pair.get("name")),
                "recipient_class": _text(recipient.get("target_class")),
                "recipient_identity_status": _text(recipient.get("identity_status")),
                "recipient_decision": _text(recipient.get("decision")),
                "matched_class": _text(pair.get("matched_class")),
                "matched_subclass": _text(pair.get("matched_subclass")),
                "matched_status": _text(pair.get("matched_status")),
                "donor_l1_source": _text(pair.get("donor_l1_source")),
                "donor_l2_status": _text(pair.get("donor_l2_status")),
                "donor_iuphar_id": _text(pair.get("donor_iuphar_id")),
                "donor_official_label": official_label(pair, families),
                "donor_taxon": _text(pair.get("donor_taxon")),
                "donor_entry_version": _text(pair.get("donor_entry_version")),
                "donor_evidence_sha256": _text(pair.get("donor_evidence_sha256")),
                "matched_accession": _text(pair.get("matched_accession")),
                "accession": _text(pair.get("accession")),
                "taxonomy_id": _text(pair.get("taxonomy_id")),
                "compara": _text(pair.get("compara")),
                "one2one": _text(pair.get("one2one")),
                "ncbi_match": _text(pair.get("ncbi_match")),
                "matched_gene_pair": _text(pair.get("matched_gene_pair")),
                "same_family": _text(pair.get("same_family")),
                "shared_pfam": _text(pair.get("shared_pfam")),
                "shared_go": _text(pair.get("shared_go")),
                "donor_function_pmids": _text(pair.get("donor_function_pmids")),
                "acceptor_function_pmids": _text(pair.get("acceptor_function_pmids")),
                "acceptor_go_not": _text(pair.get("acceptor_go_not")),
                "local_candidate": _text(pair.get("local_candidate")),
                "constraints": _text(pair.get("constraints")),
                "recipient_verdict": _text(pair.get("recipient_verdict")),
                "recipient_limitation": _text(pair.get("recipient_limitation")),
                "alternative_donors": str(len(alternatives)),
                "alternative_matched_ids": "|".join(alternatives),
                **derived,
            }
        )
    rows.sort(key=lambda row: (row["target_id"], row["matched_id"]))
    return rows


def recipient_ledger(
    pairs: Sequence[Row],
    gaps: Sequence[Row],
    operational: Sequence[Row],
    review: Mapping[str, Row],
) -> list[dict[str, str]]:
    """Build one recipient row per unique recipient of the cohort."""
    outcomes = {_text(row.get("target_id")): row for row in gaps}
    parent_switch = {
        _text(row.get("target_id"))
        for row in operational
        if _text(row.get("class_delta")) == "RF006_CHANGE"
    }
    donors_by_recipient: dict[str, set[str]] = defaultdict(set)
    classes_by_recipient: dict[str, set[str]] = defaultdict(set)
    subclasses_by_recipient: dict[str, set[str]] = defaultdict(set)
    candidates_by_recipient: dict[str, set[str]] = defaultdict(set)
    pairs_by_recipient: dict[str, int] = defaultdict(int)
    for pair in pairs:
        target_id = _text(pair.get("target_id"))
        donors_by_recipient[target_id].add(_text(pair.get("matched_id")))
        classes_by_recipient[target_id].add(_text(pair.get("matched_class")))
        subclasses_by_recipient[target_id].add(_text(pair.get("matched_subclass")))
        candidate = _text(pair.get("local_candidate"))
        if candidate:
            candidates_by_recipient[target_id].add(candidate)
        pairs_by_recipient[target_id] += 1
    rows: list[dict[str, str]] = []
    for target_id in sorted(donors_by_recipient):
        gap = outcomes.get(target_id, {})
        outcome = _text(gap.get("outcome"))
        classes = sorted(classes_by_recipient[target_id])
        arbitration = len(classes) != 1
        shared = target_id in parent_switch
        if outcome == "PROPOSAL_PENDING":
            verdict = "LOCAL_PROPOSAL_PENDING"
        elif outcome == "HYPOTHESIS_REJECTED":
            verdict = "TRANSFER_REJECTED"
        elif arbitration:
            verdict = "HOLD_ARBITRATION_REQUIRED"
        elif shared:
            verdict = "HOLD_PARENT_VERDICT_REQUIRED"
        else:
            verdict = "HOLD"
        recipient = review.get(target_id, {})
        rows.append(
            {
                "target_id": target_id,
                "name": _text(recipient.get("gold_name")),
                "parent": _text(gap.get("parent")),
                "outcome": outcome,
                "decision": _text(gap.get("decision")),
                "reason_id": _text(gap.get("reason_id")),
                "packet": _text(gap.get("packet")),
                "proposed_only": _text(gap.get("proposed_only")),
                "gold_conflict": _text(gap.get("gold_conflict")),
                "donor_count": str(len(donors_by_recipient[target_id])),
                "donor_ids": "|".join(sorted(donors_by_recipient[target_id])),
                "donor_classes": "|".join(classes),
                "donor_subclasses": "|".join(
                    sorted(subclasses_by_recipient[target_id])
                ),
                "class_disagreement": "YES" if arbitration else "NO",
                "arbitration_required": "YES" if arbitration else "NO",
                "shared_with_14681": "YES" if shared else "NO",
                "proposed_subclass": "|".join(
                    sorted(candidates_by_recipient[target_id])
                ),
                "pair_count": str(pairs_by_recipient[target_id]),
                "recipient_verdict": _text(recipient.get("decision")),
                "new_concrete_subclass": "NO",
                "coverage_delta": "0",
                "verdict": verdict,
                "verdict_reason": (
                    "recipient keeps its own status; no orthology transfer is "
                    "confirmed by this audit"
                ),
            }
        )
    return rows


def _materialize_base(
    evidence_dir: Path, out_dir: Path
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Rebuild the shared base registry through the shared generator."""
    from scripts.engineering.qa.report_target_class_stream_c_audit import (
        main as shared_main,
    )

    shared_main(
        [
            "--scope",
            "c3",
            "--evidence-dir",
            str(evidence_dir),
            "--out-dir",
            str(out_dir),
        ]
    )
    payload = json.loads((out_dir / f"{ARTIFACT}.json").read_text(encoding="utf-8"))
    return dict(payload), _read_csv(out_dir / f"{ARTIFACT}.csv")


def _validate(
    donors: Sequence[Mapping[str, str]],
    pair_rows: Sequence[Mapping[str, str]],
    recipients: Sequence[Mapping[str, str]],
) -> None:
    """Fail closed when a reproduced balance drifts."""
    donor_sources = Counter(row["donor_l1_source"] for row in donors)
    donor_subclass = Counter(
        row["donor_l2_status"]
        for row in donors
        if row["donor_l1_source"] == "iuphar_normalized"
    )
    donor_subclass_all = Counter(row["donor_l2_status"] for row in donors)
    outcomes = Counter(row["outcome"] for row in recipients)
    local_pairs = [
        row
        for row in pair_rows
        if row["donor_l2_status"] == "local"
        and row["donor_l1_source"] == "iuphar_normalized"
    ]
    local_recipients = {row["target_id"] for row in local_pairs}
    shared = {
        row["target_id"] for row in recipients if row["shared_with_14681"] == "YES"
    }
    arbitration = {
        row["target_id"] for row in recipients if row["arbitration_required"] == "YES"
    }
    if len(pair_rows) != EXPECTED_PAIRS:
        raise ValueError("pair count drift")
    if len(donors) != EXPECTED_DONORS:
        raise ValueError("donor count drift")
    if len(recipients) != EXPECTED_RECIPIENTS:
        raise ValueError("recipient count drift")
    if dict(donor_sources) != EXPECTED_DONOR_SOURCES:
        raise ValueError("donor source drift")
    if dict(donor_subclass) != EXPECTED_DONOR_SUBCLASS:
        raise ValueError("donor subclass drift")
    if dict(donor_subclass_all) != {"official": 241, "local": 10}:
        raise ValueError("donor subclass split drift")
    if dict(outcomes) != EXPECTED_RECIPIENT_OUTCOMES:
        raise ValueError("recipient outcome drift")
    if len(local_pairs) != EXPECTED_LOCAL_PAIRS:
        raise ValueError("local subclass pair drift")
    if len(local_recipients) != EXPECTED_LOCAL_RECIPIENTS:
        raise ValueError("local subclass recipient drift")
    if len(shared) != EXPECTED_SHARED_14681:
        raise ValueError("shared recipient drift")
    if len(arbitration) != EXPECTED_ARBITRATION:
        raise ValueError("arbitration recipient drift")
    if any(row["transfer_decision"] != "PROHIBITED" for row in pair_rows):
        raise ValueError("a transfer was confirmed without a reviewed decision")
    if any(row["new_concrete_subclass"] != "NO" for row in recipients):
        raise ValueError("coverage grew without a reviewed decision")


def build_registry(
    evidence_dir: Path, family_table: Path
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Build the extended orthology registry payload and the pair rows."""
    pairs = _read_csv(evidence_dir / "rf003b-pairs.csv")
    gaps = _read_csv(evidence_dir / "rf005c-remaining.csv")
    operational = _read_csv(evidence_dir / "rf005a-operational.csv")
    review = {
        row["target_id"]: row for row in _read_csv(evidence_dir / "rf003b-review.csv")
    }
    families = load_family_table(family_table)

    with tempfile.TemporaryDirectory() as temporary:
        base_payload, base_rows = _materialize_base(evidence_dir, Path(temporary))

    donors = donor_ledger(pairs, families)
    pair_rows = pair_ledger(pairs, review, families)
    recipients = recipient_ledger(pairs, gaps, operational, review)

    base_by_key = {(row["target_id"], row["matched_id"]): row for row in base_rows}
    merged: list[dict[str, str]] = []
    for row in pair_rows:
        key = (row["target_id"], row["matched_id"])
        base = base_by_key.get(key)
        if base is None:
            raise ValueError(f"base registry misses pair {key}")
        merged.append({**base, **row})
    merged.sort(key=lambda row: (row["target_id"], row["matched_id"]))

    _validate(donors, merged, recipients)

    donor_sources = Counter(row["donor_l1_source"] for row in donors)
    donor_subclass = Counter(
        row["donor_l2_status"]
        for row in donors
        if row["donor_l1_source"] == "iuphar_normalized"
    )
    donor_subclass_all = Counter(row["donor_l2_status"] for row in donors)
    outcomes = Counter(row["outcome"] for row in recipients)
    pair_verdicts = Counter(row["pair_verdict"] for row in merged)
    local_pairs = [
        row
        for row in merged
        if row["donor_l2_status"] == "local"
        and row["donor_l1_source"] == "iuphar_normalized"
    ]
    local_donors = sorted({row["matched_id"] for row in local_pairs})
    local_recipients = sorted({row["target_id"] for row in local_pairs})
    shared = sorted(
        row["target_id"] for row in recipients if row["shared_with_14681"] == "YES"
    )
    arbitration = sorted(
        row["target_id"] for row in recipients if row["arbitration_required"] == "YES"
    )
    ec_donor = next(row for row in donors if row["donor_l1_source"] == "ec_rule")
    base_inputs = dict(base_payload.get("inputs_sha256", {}))

    payload: dict[str, Any] = {
        **base_payload,
        "status": "VERIFIED",
        "extension": {
            "module": "scripts.engineering.qa.report_target_class_orthology",
            "issue": 14684,
            "base_scope": "c3",
            "base_artifact": f"{ARTIFACT}",
            "pair_ledger": f"{ARTIFACT}.csv",
        },
        "inputs_sha256": {
            **base_inputs,
            "rf003b-review.csv": _sha256_file(evidence_dir / "rf003b-review.csv"),
            "rf005a-operational.csv": _sha256_file(
                evidence_dir / "rf005a-operational.csv"
            ),
            "_IUPHAR_family.csv": (
                _sha256_file(family_table) if family_table.exists() else ""
            ),
        },
        "balances": {
            "pairs": len(merged),
            "donors": len(donors),
            "recipients": len(recipients),
            "donor_sources": dict(donor_sources),
            "donor_subclass": dict(donor_subclass),
            "donor_subclass_including_ec_rule": dict(donor_subclass_all),
            "recipient_outcomes": dict(outcomes),
            "local_subclass_pairs": len(local_pairs),
            "local_subclass_donors": len(local_donors),
            "local_subclass_recipients": len(local_recipients),
            "shared_with_14681": len(shared),
            "arbitration_recipients": len(arbitration),
            "transfer_allowed": sum(
                1 for row in merged if row["transfer_decision"] != "PROHIBITED"
            ),
            "new_concrete_subclass_recipients": sum(
                1 for row in recipients if row["new_concrete_subclass"] != "NO"
            ),
            "coverage_delta": sum(int(row["coverage_delta"]) for row in recipients),
        },
        "pair_verdict_counts": dict(sorted(pair_verdicts.items())),
        "official_label_unresolved_donors": sorted(
            row["donor_id"] for row in donors if not row["donor_official_label"]
        ),
        "local_subclass_donors": local_donors,
        "local_subclass_recipients": local_recipients,
        "shared_with_14681": shared,
        "arbitration_recipients": arbitration,
        "ec_rule_donor": ec_donor,
        "ec_rule_recipients": list(EC_RULE_RECIPIENTS),
        "ledgers": {
            "donors": donors,
            "recipients": recipients,
            "pairs": {
                "file": f"{ARTIFACT}.csv",
                "rows": len(merged),
                "columns": list(merged[0].keys()) if merged else [],
                "verdicts": dict(sorted(pair_verdicts.items())),
            },
        },
    }
    return payload, merged


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=EVIDENCE_RELATIVE,
        help="directory holding the pinned RF-003b and RF-005c evidence",
    )
    parser.add_argument(
        "--family-table",
        type=Path,
        default=FAMILY_TABLE_RELATIVE,
        help="tracked GtoPdb family table used for the official donor label",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="output directory; defaults to the evidence directory",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    evidence_dir: Path = args.evidence_dir
    out_dir: Path = args.out_dir or evidence_dir
    payload, rows = build_registry(evidence_dir, args.family_table)
    _write_csv(out_dir / f"{ARTIFACT}.csv", list(rows[0].keys()), rows)
    _write_json(out_dir / f"{ARTIFACT}.json", payload)
    sys.stdout.write(f"c3: {payload['status']} -> {ARTIFACT}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
