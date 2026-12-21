"""Attach the original scientific assessment to the RF-103 research readback."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from .addressed_profile import AddressedProfile, Readback, Row, load_addressed_profile
from .csv_io import read_csv_records

_GPCR = "G protein-coupled receptors"
_GPCR_PIN = "4bf5de0c1b80d548b413ecf4bb29f33c011783191ba704790903816267df6635"  # pragma: allowlist secret
_KEY = ("target_id", "component_id", "accession", "taxon", "form_sha256", "batch")
type Record = Mapping[str, str]


@dataclass(frozen=True, slots=True)
class Assessment:
    """Original one-based CSV record, kept separate from the projected labels."""

    source: str
    position: int
    record: Record
    previous_labels: str


@dataclass(frozen=True, slots=True)
class ReviewedDecision:
    """Keep scientific evidence and the RF-103 refusal together."""

    assessment: Assessment
    readback: Readback


@dataclass(frozen=True, slots=True)
class ReviewedProfile:
    """Bind an externally addressed record to its reviewed form before use."""

    addressed: AddressedProfile
    reviews: Mapping[str, Assessment]

    def project(self, target: str, row: Row) -> ReviewedDecision:
        """Return only unchanged historical values for this version of the cohort."""
        review = self.reviews[target]
        observed = self.addressed.project(target, row)
        if (
            observed.identity != "MATCHED"
            or observed.l2d_admission != "DENIED"
            or observed.projection_changed is not False
            or observed.effective_subclasses is None
            or observed.target_subclass_evidence is None
        ):
            raise ValueError(f"unverified RF-103 result for {target}")
        record = review.record
        if (
            row["target_id"] != target
            or row["primary_component_id"] != int(record["component_id"])
            or row["taxonomy_id"] != int(record["taxon"])
            or sha256(str(row["component_descriptions"]).encode()).hexdigest()
            != record["form_sha256"]
            or json.loads(str(row["target_components"]))["accession"]
            != record["accession"]
            or observed.effective_subclasses != review.previous_labels
            or observed.effective_subclasses != row["effective_subclasses"]
            or observed.target_subclass_evidence != row["target_subclass_evidence"]
        ):
            raise ValueError(f"review and Gold form disagree for {target}")
        if "gold_evidence_sha256" in record:
            _verify_packet(record, row, observed.target_subclass_evidence)
        elif (
            observed.reason != record["reason"]
            or observed.effective_subclasses != "[]"
            or row["effective_class"] != "Receptor"
            or row["iuphar_target_id"] is not None
            or row["iuphar_subclasses"] != "[]"
        ):
            raise ValueError(f"GPCR evidence drift for {target}")
        return ReviewedDecision(review, observed)

    def replay(self, rows: Iterable[Row]) -> tuple[ReviewedDecision, ...]:
        """Require every reviewed target exactly once, without historical controls."""
        results = {}
        for row in rows:
            key = row.get("target_id")
            if not isinstance(key, str) or key not in self.reviews or key in results:
                raise ValueError("foreign or duplicate review key")
            results[key] = self.project(key, row)
        if results.keys() != self.reviews.keys():
            raise ValueError("incomplete review")
        return tuple(results[k] for k in sorted(results))


def _checked(path: Path, expected: str) -> bytes:
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"review checksum mismatch: {path.name}")
    return data


def _match(record: Record, original: Record) -> None:
    if (
        any(record[k] != original[k] for k in _KEY)
        or original["in_l2c"] != "0"
        or original["production_admitted"] != "0"
    ):
        raise ValueError("review outside the RF-101 gap")


def load_gpcr_profile(root: Path) -> ReviewedProfile:
    """Verify both original batches once. Keep the raw synonym as provenance."""
    addressed = load_addressed_profile(root)
    folder = root / "reports/evidence/14833"
    manifest = json.loads(_checked(folder / "manifest.json", _GPCR_PIN))
    inputs = manifest["source_sha256"]

    def records(name: str) -> tuple[dict[str, str], ...]:
        key = "reports/evidence/" + name
        return read_csv_records(_checked(root / key, inputs[key]))[1]

    registry = {
        r["target_id"]: r
        for r in records("14782/decisions-979.csv")
        if r["parent"] == "Receptor"
    }
    decisions = {r["target_id"]: r for r in records("14812/eligibility.csv")}
    reviews = {}
    for position, record in enumerate(records("14833/review.csv"), 1):
        key = record["target_id"]
        original = registry[key]
        _match(record, original)
        if (
            key in reviews
            or record["raw"]
            != {"GPCR_42": "GPCR", "RF005C_594": _GPCR}[record["batch"]]
            or record["canonical"] != _GPCR
            or original["approved_label"] != _GPCR
            or record["flags"] != decisions[key]["rf102_flags"]
            or record["reason"] != decisions[key]["reason"]
            or record["disposition"] != "HOLD"
            or record["admitted"] != "0"
        ):
            raise ValueError("inconsistent GPCR review")
        reviews[key] = Assessment(
            "14833/review.csv",
            position,
            MappingProxyType(record),
            original["previous_labels"],
        )
    if reviews.keys() != registry.keys() or len(reviews) != 86:
        raise ValueError("incomplete GPCR evidence")
    return ReviewedProfile(addressed, MappingProxyType(reviews))


def _verify_packet(record: Record, row: Row, proof: str) -> None:
    historical = json.loads(proof)
    if (
        sha256(proof.encode()).hexdigest() != record["gold_evidence_sha256"]
        or historical["reason"] != record["gold_v13_reason"]
        or row["entity_id"] != record["entity_id"]
        or row["effective_class"] != record["parent"]
    ):
        raise ValueError("packet and Gold evidence disagree")
    if record["parent"] == _OTHER:
        _verify_other(record, row)
        return
    if record["parent"] != "Enzyme":
        raise ValueError("unknown packet parent")
    assignment = historical["effective_subclass"]
    ec = json.loads(str(row["ec_evidence"]))
    expected_sources = None if record["reason"] == "no_bound_ec" else ec["sources"]
    if (
        historical.get("ec_sources") != expected_sources
        or assignment["reason"] != record["reason"]
        or assignment["kind"] != "unresolved"
        or row["effective_subclasses"] != '["Unresolved enzyme subclass"]'
    ):
        raise ValueError("unresolved EC evidence changed")


# Public SHA-256 digests of the three revision 2 manifests.
_ENZYME_PACKETS = {
    14906: "c3643fcd68b60c79366c56ad9c342905619ec2a29cf9f16bee37be26e724f312",  # pragma: allowlist secret
    14907: "110aae56e44d0f6389fbfb5436115c3a17e3f1fde3a1e49574be61492bf01840",  # pragma: allowlist secret
    14908: "f2984098ec5d7a1c36000adb82ec026feae20cf72a69b2beeb2b94d81c8e9c60",  # pragma: allowlist secret
}


def _check_packet_row(
    item: Record, original: Record, expected_target: str, pos: int
) -> None:
    _match(item, original)
    if (
        item["target_id"] != expected_target
        or item["seq"] != str(pos)
        or any(
            item[k] != original[k] for k in ("parent", "entity_id", "approved_label")
        )
        or item["verdict"] != "HOLD"
        or item["gate"] != "PENDING_INDEPENDENT_REVIEW"
        or item["production_admitted"] != "0"
    ):
        raise ValueError("unverified packet row")


def _packet_profile(
    root: Path, parent: str, packets: Mapping[int, str]
) -> ReviewedProfile:
    addressed = load_addressed_profile(root)
    evidence = root / "reports/evidence"
    reviews: dict[str, Assessment] = {}
    originals: dict[str, dict[str, str]] = {}
    ordered: list[str] = []
    registry = b""
    for packet, (issue, pin) in enumerate(packets.items(), 1):
        manifest = json.loads(_checked(evidence / str(issue) / "manifest.json", pin))
        registry_digest = manifest["source_sha256"]["decisions-979.csv"]
        if not reviews:
            registry = _checked(evidence / "14782/decisions-979.csv", registry_digest)
            originals = {
                r["target_id"]: r
                for r in read_csv_records(registry)[1]
                if r["parent"] == parent and r["in_l2c"] == "0"
            }
            ordered = sorted(originals)
        if (
            manifest["revision"] != 2
            or manifest["parent"] != parent
            or manifest["start_index"] != len(reviews)
            or manifest["cohort_total"] != len(ordered)
            or sha256(registry).hexdigest() != registry_digest
        ):
            raise ValueError("unexpected scientific review revision")
        name = f"{issue}/packet{packet}-review.csv"
        _, rows = read_csv_records(_checked(evidence / name, manifest["csv_sha256"]))
        if len(rows) != manifest["packet_total"]:
            raise ValueError("incomplete packet")
        for pos, item in enumerate(rows, 1):
            target = item["target_id"]
            original = originals[target]
            _check_packet_row(item, original, ordered[len(reviews)], pos)
            reviews[target] = Assessment(
                name, pos, MappingProxyType(item), original["previous_labels"]
            )
    if not reviews or reviews.keys() != originals.keys():
        raise ValueError("incomplete reviewed cohort")
    return ReviewedProfile(addressed, MappingProxyType(reviews))


def load_enzyme_profile(root: Path) -> ReviewedProfile:
    """Use the reviewed EC cohort only, excluding all historical assignments."""
    return _packet_profile(root, "Enzyme", _ENZYME_PACKETS)


# Public manifest digests for the four corrected RF-104 packets (revision 2).
_OTHER_PACKETS = {
    14902: "22b009d9b4e1cb4d831f5cd924f687ca64a37f0a3f0270dface0a3c0048e0e44",  # pragma: allowlist secret
    14903: "ef361777753b917c02b0f4d1e8cc8435f15b3e5de400aed9f5b8d9239a9702b9",  # pragma: allowlist secret
    14904: "6bbbd3d64b9248d4dedba45f2f4cdd366a0ee398a2e6ebbf13c45334021b9972",  # pragma: allowlist secret
    14905: "97ccd3e92f23508f5cfbbcfd803c05309e17ca128955fc37f0733a53e1622f95",  # pragma: allowlist secret
}
_OTHER = "Other Protein Target"


def _other_labels(record: Record) -> str:
    if record["gold_v13_reason"] == "direct_provider_family_type":
        return '["Other protein targets"]'
    if record["gold_v13_reason"] in {"parent_class_unconfirmed", "source_unavailable"}:
        return "[]"
    raise ValueError("unexpected RF-104 evidence")


def _verify_other(record: Record, row: Row) -> None:
    """Keep the official generic label distinct from a proposed family."""
    labels = _other_labels(record)
    official = record["gold_v13_reason"] == "direct_provider_family_type"
    if (
        (row["iuphar_target_id"] is not None) != official
        or row["iuphar_subclasses"] != labels
        or row["effective_subclasses"] != labels
    ):
        raise ValueError("Other Protein Target evidence changed")


def load_other_protein_profile(root: Path) -> ReviewedProfile:
    """Bind RF-104 assessments to RF-103 without admitting any proposed label."""
    return _packet_profile(root, _OTHER, _OTHER_PACKETS)
