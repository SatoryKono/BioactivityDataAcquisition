"""TC-RF-207. Bind activity conclusions to one component and form."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from bioetl.domain.normalization.target_ec_decision import _validate_source_scope
from iuphar_target_class.ec_carryover_audit import HISTORY_VERSION
from iuphar_target_class.enzyme_activity_cases import (
    CHAPERONE_ACCESSIONS,
    MATRIX_CONTROLS,
    NAMED_CASES,
    PROTOCOL_VERSION,
    SOURCE_JOURNAL,
    ec_code,
)

Row = Mapping[str, str]
_ENZYME_COUNT = 2057
_REGISTRY_COUNT = 685
_TRANSFERRED = 58
_PARENTS = frozenset({"Enzyme", "Transporter"})
_OPEN_DEPENDENCIES = ("#14618", "#14621")


def _index(rows: Iterable[Row], key: str = "target_id") -> dict[str, Row]:
    result: dict[str, Row] = {}
    for row in rows:
        item = row[key]
        if not item or item in result:
            raise ValueError(f"missing or duplicate {key}: {item}")
        result[item] = row
    return result


def _digest(ids: Iterable[str]) -> str:
    payload = "".join(item + "\n" for item in sorted(ids))
    return hashlib.sha256(payload.encode()).hexdigest()


def expand_ec_sources(evidence: Mapping[str, object]) -> list[dict[str, object]]:
    """Split ec_evidence.sources into observations and mark complex-only reactions."""
    sources = evidence.get("sources")
    if not isinstance(sources, list):
        raise ValueError("ec_evidence.sources missing")
    observations: list[dict[str, object]] = []
    for source in sources:
        if not isinstance(source, Mapping):
            raise ValueError("invalid EC observation")
        scope_ok = True
        scope_error = ""
        try:
            _validate_source_scope(source, evidence)
        except (KeyError, TypeError, ValueError) as exc:
            scope_ok = False
            scope_error = str(exc)
        reaction_scope = source.get("reaction_scope", "unspecified")
        observations.append(
            {
                "provider": source.get("provider"),
                "accession": source.get("accession"),
                "target_id": source.get("target_id"),
                "component_bound": source.get("component_bound"),
                "raw": source.get("raw"),
                "scope_ok": scope_ok,
                "scope_error": scope_error,
                "reaction_scope": reaction_scope,
                "complex_only": reaction_scope == "complex",
            }
        )
    return observations


def compare_publication_scope(
    source: Mapping[str, object],
    evidence: Mapping[str, object],
    publication: Mapping[str, str],
) -> dict[str, object]:
    """Compare _validate_source_scope with the scope named by the publication."""
    observations = expand_ec_sources({**evidence, "sources": [source]})
    observed = observations[0]
    mismatches = [
        field
        for field in ("accession", "taxon", "component_id", "target_id")
        if publication.get(field)
        and publication.get(field)
        != str(
            {
                "accession": evidence.get("accession"),
                "taxon": evidence.get("taxon"),
                "component_id": evidence.get("component_id"),
                "target_id": evidence.get("target_id"),
            }[field]
        )
    ]
    return {
        "scope_ok": observed["scope_ok"],
        "publication_mismatches": mismatches,
        "complex_only": observed["complex_only"],
        "proves_subunit_catalysis": bool(
            observed["scope_ok"] and not mismatches and not observed["complex_only"]
        ),
    }


def reject_foreign_accession(expected: str, observed: str) -> dict[str, object]:
    matched = expected == observed and bool(expected)
    return {
        "expected": expected,
        "observed": observed,
        "matched": matched,
        "proves_catalysis": False if not matched else None,
        "decision": "HOLD",
    }


def reject_complex_without_subunit(
    *, component_bound: bool, reaction_scope: str
) -> dict[str, object]:
    proves = component_bound and reaction_scope == "subunit"
    return {
        "component_bound": component_bound,
        "reaction_scope": reaction_scope,
        "proves_subunit_catalysis": proves,
        "decision": "HOLD" if not proves else "OBSERVED",
    }


def reject_incomplete_ec(raw: str) -> dict[str, object]:
    tokens = [token for token in raw.split("|") if token]
    incomplete = any(token.endswith(".-") or token.endswith(".-.-") for token in tokens)
    return {
        "raw": raw,
        "incomplete": incomplete,
        "confirms_subclass": False if incomplete else None,
        "decision": "HOLD" if incomplete else "OBSERVED",
    }


def transporter_observation(
    *,
    assay_object: str,
    substrate: str,
    membrane: str,
    effect: str,
    role: str,
    excluded: Sequence[str],
) -> dict[str, object]:
    if role not in {"direct_transfer", "partner_localization", "indirect_phenotype"}:
        raise ValueError("unknown transporter role")
    return {
        "assay_object": assay_object,
        "substrate": substrate,
        "membrane": membrane,
        "effect": effect,
        "role": role,
        "excluded_alternatives": list(excluded),
        "decision": "HOLD",
    }


def _require_matrix(enzymes: Mapping[str, Row]) -> list[dict[str, Any]]:
    cases = []
    named = {row["target_id"]: row for row in NAMED_CASES}
    for target_id, expected in MATRIX_CONTROLS.items():
        row = enzymes.get(target_id)
        if row is None:
            raise ValueError(f"matrix control absent: {target_id}")
        actual = (
            row["accession"],
            row["taxon"],
            row["component_id"],
            row["label"],
        )
        wanted = (
            expected["accession"],
            expected["taxon"],
            expected["component_id"],
            expected["label"],
        )
        if actual != wanted or expected["ec"] not in {
            row["component_ec"],
            row["reaction_ec"],
            row["active_ec"],
        }:
            raise ValueError(f"matrix identity drift: {target_id}")
        case = dict(named[target_id])
        case["original"] = {
            "label": row["label"],
            "component_ec": row["component_ec"],
            "reaction_ec": row["reaction_ec"],
            "disposition": row["disposition"],
            "pmids": row["pmids"],
            "cautions": row["cautions"],
        }
        cases.append(case)
    return cases


def _registry_selection(registry: Mapping[str, Row]) -> list[dict[str, Any]]:
    selected = []
    for target_id in sorted(registry):
        row = registry[target_id]
        if row["gold_parent"] not in _PARENTS:
            continue
        selected.append(
            {
                "target_id": target_id,
                "accession": row["accession"],
                "taxon": row["taxonomy_id"],
                "component_id": row["component_id"],
                "gold_parent": row["gold_parent"],
                "decision": "HOLD",
                "reason": "registry parent is not form-bound activity evidence",
                "affects": "role_annotation",
                "class_change": False,
                "write_allowed": False,
                "in_primary_decision": True,
            }
        )
    return selected


def _named_index() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for case in NAMED_CASES:
        target_id = str(case["target_id"])
        if target_id in result:
            raise ValueError(f"duplicate named case: {target_id}")
        result[target_id] = dict(case)
    return result


def _transferred(
    enzymes: Mapping[str, Row], remaining_ids: set[str]
) -> list[dict[str, Any]]:
    rows = [row for row in enzymes.values() if row["disposition"] == "transferred_ec"]
    if len(rows) != _TRANSFERRED:
        raise ValueError("transferred EC count drift")
    conclusions = []
    for row in sorted(rows, key=lambda item: item["target_id"]):
        if row["target_id"] in remaining_ids:
            raise ValueError("transferred EC overlaps remaining cohort")
        conclusions.append(
            {
                "target_id": row["target_id"],
                "accession": row["accession"],
                "taxon": row["taxon"],
                "component_id": row["component_id"],
                "function_decision": "HOLD",
                "nomenclature_decision": "HOLD",
                "nomenclature_ref": HISTORY_VERSION,
                "original_ec": {
                    "component_ec": row["component_ec"],
                    "reaction_ec": row["reaction_ec"],
                },
                "write_allowed": False,
            }
        )
    return conclusions


def _handoff(cases: Sequence[Mapping[str, Any]]) -> list[dict[str, object]]:
    return [
        {
            "protocol_version": PROTOCOL_VERSION,
            "target_id": case["target_id"],
            "source": case.get("source", case.get("reason")),
            "scope": {
                "accession": case.get("accession"),
                "taxon": case.get("taxon"),
                "component_id": case.get("component_id"),
            },
            "decision": case["decision"],
            "accepted_for_14661": False,
        }
        for case in cases
    ]


def verify_enzyme_activity(
    enzymes: Iterable[Row],
    registry: Iterable[Row],
    *,
    remaining: Iterable[Row] | None = None,
    appendix: bytes | None = None,
    gold: Iterable[Mapping[str, object]] | None = None,
) -> dict[str, Any]:
    """Return a versioned read-only protocol. Missing inputs stay BLOCKED."""
    enzyme_rows = _index(enzymes)
    registry_rows = _index(registry)
    if len(enzyme_rows) != _ENZYME_COUNT or len(registry_rows) != _REGISTRY_COUNT:
        raise ValueError("enzyme or registry count drift")
    remaining_ids = (
        {row["target_id"] for row in remaining} if remaining is not None else set()
    )
    matrix = _require_matrix(enzyme_rows)
    named = _named_index()
    registry_cases = _registry_selection(registry_rows)
    transferred = _transferred(enzyme_rows, remaining_ids)
    control_ids = set(MATRIX_CONTROLS)
    registry_ids = set(registry_rows)
    overlap = {
        "matrix_in_registry": sorted(control_ids & registry_ids),
        "matrix_in_enzymes": sorted(control_ids & set(enzyme_rows)),
        "enzymes_in_registry": sorted(set(enzyme_rows) & registry_ids),
    }
    if overlap["matrix_in_registry"] or overlap["enzymes_in_registry"]:
        raise ValueError("unexpected control or enzyme overlap with registry 685")
    selected = {case["target_id"]: case for case in registry_cases}
    for target_id, case in named.items():
        selected[target_id] = case
    appendix_selection = "BLOCKED" if appendix is None else "SUPPLIED_NOT_RECONCILED"
    gold_comparison = "BLOCKED" if gold is None else "SUPPLIED_NOT_COMPARED"
    blockers = [
        "appendix A extract is not reconciled",
        "Gold v13 rows are not compared",
        "independent specialist review is NOT_RUN",
        "dependencies still open: " + ", ".join(_OPEN_DEPENDENCIES),
        "lists 67 and 158 cannot be reconciled without appendix A",
    ]
    handoff_cases = list(selected.values())
    return {
        "status": "BLOCKED",
        "protocol_version": PROTOCOL_VERSION,
        "write_allowed": False,
        "independent_review": "NOT_RUN",
        "appendix_selection": appendix_selection,
        "gold_comparison": gold_comparison,
        "list_67_158": "BLOCKED",
        "controls_expand_lists": False,
        "enzyme_rows": len(enzyme_rows),
        "registry_rows": len(registry_rows),
        "registry_activity_rows": len(registry_cases),
        "named_cases": len(named),
        "selected_ids": len(selected),
        "matrix_controls": matrix,
        "overlap": overlap,
        "registry_cases": registry_cases,
        "cases": [selected[key] for key in sorted(selected)],
        "transferred_ec": transferred,
        "chaperone_accessions": CHAPERONE_ACCESSIONS,
        "source_journal": list(SOURCE_JOURNAL),
        "input_hashes": {
            "enzymes_ids": _digest(enzyme_rows),
            "registry_ids": _digest(registry_rows),
        },
        "blockers": blockers,
        "handoff_14661": _handoff(handoff_cases),
        "open_dependencies": list(_OPEN_DEPENDENCIES),
    }


def encode_transport_roles() -> dict[str, dict[str, object]]:
    """Separate direct transfer, partner localization and indirect phenotype."""
    return {
        "RFT1": transporter_observation(
            assay_object="purified Rft1",
            substrate="M5GN2-PP-Dol",
            membrane="lipid bilayer",
            effect="translocation",
            role="direct_transfer",
            excluded=("indirect glycosylation phenotype only",),
        ),
        "TMED10": transporter_observation(
            assay_object="TMED10",
            substrate="leaderless cargo",
            membrane="liposome and ER-Golgi intermediate compartment",
            effect="cargo translocation",
            role="direct_transfer",
            excluded=("paralog transfer",),
        ),
        "SEC61B": transporter_observation(
            assay_object="SEC61B",
            substrate="nascent polypeptide",
            membrane="ER",
            effect="proximity",
            role="partner_localization",
            excluded=("independent pore", "SEC61A1 function transfer"),
        ),
        "TMEM14C": transporter_observation(
            assay_object="mouse TMEM14C study",
            substrate="heme synthesis readout",
            membrane="not established for human Q9P0S9",
            effect="phenotype",
            role="indirect_phenotype",
            excluded=("human transporter mechanism",),
        ),
    }


def publication_scope_example() -> dict[str, object]:
    """Negative scope example: complex reaction without a bound subunit."""
    evidence = {
        "target_id": "CHEMBL4105969",
        "taxon": "9606",
        "accession": "Q9NSD9",
        "component_id": "17821",
    }
    source = {
        "provider": "uniprot",
        "accession": "Q9NSD9",
        "target_id": "CHEMBL4105969",
        "taxonomy_id": "9606",
        "primary_component_id": "17821",
        "component_bound": True,
        "raw": ec_code(6, 1, 1, 20),
        "reaction_scope": "complex",
    }
    publication = {
        "accession": "Q9NSD9",
        "taxon": "9606",
        "component_id": "17821",
        "target_id": "CHEMBL4105969",
    }
    return compare_publication_scope(source, evidence, publication)


def canonical_report(report: Mapping[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
