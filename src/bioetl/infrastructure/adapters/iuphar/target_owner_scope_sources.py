"""Bind RF113 adjunct card conclusions to their own immutable provider archives."""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Mapping
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from bioetl.infrastructure.adapters.iuphar.target_owner_ai_sources import (
    AIReviewSourceBundle,
)
from bioetl.infrastructure.adapters.iuphar.target_owner_review_authority import (
    strict_json,
)

_SHA256 = "sha256"
_TAXON = "taxon"
_COMPONENT_ID = "component_id"
_ACCESSION = "accession"


WAVES = {
    "supplemental": ("supplemental-evidence.jsonl", "supplemental-review.csv"),
    "wave2": ("wave2-evidence.jsonl", "wave2-review.csv"),
    "qa": ("qa-scientific-evidence.jsonl", "qa-scientific-review.csv"),
}


def sha(raw: bytes) -> str:
    """Return the digest of the exact artifact bytes."""
    return hashlib.sha256(raw).hexdigest()


def obj(value: object) -> dict[str, object]:
    """Require a structured record instead of accepting an incomplete scalar."""
    if not isinstance(value, dict):
        raise ValueError("RF113 evidence requires an object")
    return value


def _resolve(
    source: AIReviewSourceBundle, archive: ZipFile, value: object
) -> dict[str, object]:
    pin = obj(value)
    name = pin.get("frozen_file", pin.get("file"))
    pointer = pin.get("json_pointer", pin.get("pointer"))
    if not isinstance(name, str) or not isinstance(pointer, str):
        raise ValueError("RF113 evidence lacks an exact provider pointer")
    reference = {"file": name, _SHA256: pin.get(_SHA256)}
    if pointer:
        return obj(source.reference({**reference, "json_pointer": pointer}))
    source.reference(reference)
    return obj(strict_json(archive.read(name)))


def _identity(
    source: AIReviewSourceBundle,
    archive: ZipFile,
    evidence: dict[str, object],
    native: Mapping[str, object],
) -> None:
    identity = obj(native["canonical_identity_before"])
    bronze = obj(native["pinned_bronze_component"])
    pins = obj(evidence["source_pins"])
    target = _resolve(source, archive, pins["target"])
    component = _resolve(source, archive, pins["component"])
    protein = _resolve(source, archive, pins["uniprot"])
    components = target.get("target_components")
    if not isinstance(components, list) or len(components) != 1:
        raise ValueError("RF113 provider target lacks the exact single component")
    target_component = obj(components[0])
    sequence = component.get("sequence")
    if not isinstance(sequence, str) or not sequence:
        raise ValueError("RF113 provider component lacks its actual sequence")
    if not all(
        (
            target.get("target_chembl_id") == identity["target_id"],
            target.get("target_type") == identity["target_type"],
            str(target.get("tax_id")) == identity[_TAXON],
            str(target_component.get(_COMPONENT_ID)) == identity[_COMPONENT_ID],
            target_component.get(_ACCESSION) == identity[_ACCESSION],
            str(component.get(_COMPONENT_ID)) == identity[_COMPONENT_ID],
            str(component.get("tax_id")) == identity[_TAXON],
            component.get(_ACCESSION)
            == protein.get("primaryAccession")
            == identity[_ACCESSION],
            str(obj(protein["organism"])["taxonId"]) == identity[_TAXON],
            obj(protein["sequence"])["value"] == sequence,
            sha(sequence.encode()) == bronze["sequence_sha256"],
            len(sequence) == bronze["sequence_length_aa"],
            component.get("description") == bronze["description"],
        )
    ):
        raise ValueError("RF113 provider, native and frozen Bronze identities differ")
    for group, field in (
        ("quickgo", "record" if "identity_provenance" in evidence else "annotation"),
        ("relevant_uniprot_comments", "comment"),
    ):
        entries = pins[group]
        if not isinstance(entries, list):
            raise ValueError("RF113 scientific provider evidence lacks its records")
        for raw in entries:
            entry = obj(raw)
            if _resolve(source, archive, entry["source"]) != entry[field]:
                raise ValueError(
                    "RF113 extracted scientific evidence differs from raw source"
                )


def _literature(
    source: AIReviewSourceBundle,
    archive: ZipFile,
    evidence: dict[str, object],
    row: Mapping[str, str],
) -> None:
    literature = evidence.get("primary_literature")
    if not isinstance(literature, list) or not literature:
        raise ValueError(
            "RF113 scientific wave lacks its primary literature references"
        )
    pmids: set[str] = set()
    abstract_count = 0
    for value in literature:
        pin = obj(value)
        name = pin.get("raw_file", pin.get("file"))
        index = pin.get("article_index")
        if not isinstance(name, str) or type(index) is not int or index < 0:
            raise ValueError("RF113 literature pointer is incomplete")
        source.reference({"file": name, _SHA256: pin.get(_SHA256)})
        articles = fromstring(archive.read(name)).findall("PubmedArticle")
        if index >= len(articles):
            raise ValueError("RF113 literature pointer does not resolve")
        article = articles[index]
        pmid = article.findtext("./MedlineCitation/PMID")
        if pmid != pin.get("pmid") or pmid is None or pmid in pmids:
            raise ValueError(
                "RF113 literature citation differs from the frozen primary record"
            )
        pmids.add(pmid)
        abstract_count += int(
            bool(article.findall("./MedlineCitation/Article/Abstract/AbstractText"))
        )
    if pmids != set(row["primary_pmids"].split(";")) or abstract_count == 0:
        raise ValueError("RF113 literature roster or abstract evidence is incomplete")


def supplementary_conclusions(
    files: Mapping[str, bytes], native: Mapping[str, dict[str, object]]
) -> dict[str, tuple[str, str, str, str]]:
    """Reconcile uniquely supported independent wave results with native identity."""
    result: dict[str, tuple[str, str, str, str]] = {}
    for wave, names in WAVES.items():
        result.update(_wave_conclusions(files, native, wave, names))
    return result


def _wave_conclusions(
    files: Mapping[str, bytes],
    native: Mapping[str, dict[str, object]],
    wave: str,
    names: tuple[str, str],
) -> dict[str, tuple[str, str, str, str]]:
    evidence_name, csv_name = names
    result: dict[str, tuple[str, str, str, str]] = {}
    with ZipFile(io.BytesIO(files[f"{wave}-source-bundle.zip"])) as archive:
        source = AIReviewSourceBundle(archive, files[f"{wave}-source-manifest.json"])
        raw = archive.read(evidence_name)
        key = "target_id" if wave == "qa" else "target_chembl_id"
        label_key = (
            "candidate_primary_subclass" if wave == "qa" else "candidate_subclass"
        )
        rows = list(
            csv.DictReader(io.StringIO(archive.read(csv_name).decode("utf-8-sig")))
        )
        by_target = {row[key]: row for row in rows}
        if len(by_target) != len(rows):
            raise ValueError("RF113 duplicate scientific wave target")
        seen: set[str] = set()
        for line in raw.splitlines():
            evidence = obj(strict_json(line))
            identity = obj(evidence["identity"])
            target = str(identity[key])
            if target in seen or target not in by_target:
                raise ValueError("RF113 wave CSV and evidence roster differ")
            seen.add(target)
            actual = native.get(target)
            if actual is None or actual["scientific_source_bundle"] != wave:
                continue
            row = by_target[target]
            parent = evidence.get("candidate_parent")
            label = evidence.get(label_key)
            status = evidence.get("scientific_disposition")
            if not all(
                (
                    isinstance(parent, str),
                    isinstance(label, str),
                    isinstance(status, str),
                    parent == row["candidate_parent"],
                    label == row[label_key],
                    status == row["scientific_disposition"],
                    str(status).startswith("SUPPORTED_EXACT_"),
                    row["authority_disposition"] == "HOLD_AI_ONLY_NO_HUMAN_AUTHORITY",
                    evidence.get("supported_exact_variants")
                    == [{"parent": parent, "subclass": label}],
                    sha(raw) == actual["scientific_source_artifact_sha256"],
                    all(row.get(k) == str(v) for k, v in identity.items()),
                )
            ):
                raise ValueError(
                    "RF113 wave requires one exact independent scientific conclusion"
                )
            _identity(source, archive, evidence, actual)
            _literature(source, archive, evidence, row)
            result[target] = (str(parent), str(label), str(status), sha(line))
        if seen != by_target.keys():
            raise ValueError("RF113 wave evidence is incomplete")
    return result
