"""RF-109 research candidate L2D. Assemble named refusals without a release grant.

The candidate is unadmitted. Historical L2C labels stay bound to the L2C
profile hash. This version records a new L2D decision for every key and
does not write source tables or operational admission.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from bioetl.domain.normalization.target_classification_correction import (
    RULES_VERSION,
    CorrectionRequest,
    evaluate_correction,
)
from bioetl.domain.normalization.target_effective_subclass_scope import L2C_PROFILE
from bioetl.domain.normalization.target_family_subclass_catalog import (
    FAMILY_SUBCLASS_SOURCE_SHA256,
)

from .csv_io import read_csv_records
from .effective_policy import L2D_CANDIDATE_RULES_VERSION
from .stage0.io import atomic_write_bytes, canonical_csv_bytes, canonical_json_bytes

L2D_PROFILE = "e1ad32a8dd861809e8d7608a79617d63ed2341e4d5b014b717100081cae0e1cf"  # pragma: allowlist secret
ISSUE = 14804
PARENT = 14624
PROTOCOL = "RF-109-l2d-run-v1"
BASE = "e9c311bd842ce561c51ae7cd27581e49a442ea06"  # pragma: allowlist secret
TEMPLATE = Path(
    "configs/reference/iuphar/v37-offline-l2d/profile-offline.template.json"
)
L2C_TEMPLATE = Path(
    "configs/reference/iuphar/v37-offline-l2c/profile-offline.template.json"
)
EVIDENCE = Path("reports/evidence/14804")
_MANIFEST_14803 = "reports/evidence/14803/input-manifest.json"
_SUMMARY_14812 = "reports/evidence/14812/summary.json"
_ELIGIBILITY_14812 = "reports/evidence/14812/eligibility.csv"
_READBACK_14813 = "reports/evidence/14813/readback.csv"
_RUNBOOK = "docs/05-operations/runbooks/iuphar-target-classification.md"
# Exact reviewed RF-109 input from ac43efccb54b76da58b7a2f7235087217227e6d4
# (Git blob d05f0e037559df6f40f0e701fbdee62f4d289255).
_RUNBOOK_ARCHIVE = "reports/evidence/14804/inputs/runbook-rf109-rechecked.txt"
_SNAPSHOT_MODELS = "src/bioetl/infrastructure/adapters/iuphar/snapshot_models.py"
_RUNBOOK_14803 = "cc04323acb59d92db98ca28ba2da6536a46755a390ef137dd8612456183e8e2d"  # pragma: allowlist secret
_RUNBOOK_CURRENT = "231a8ffe56131bde5763ac57606f1af72ee9f074cb6b6f1f1dbd5e43f953f15e"  # pragma: allowlist secret
_SNAPSHOT_MODELS_14803 = "a055c60d91d91e0c4b185dc342d0a7bb58b628d02de432e3dffec47f7e708985"  # pragma: allowlist secret
_SNAPSHOT_MODELS_L2D = "8bf8d5a55449d81b32edff4c08cdbf8504adc17684410348d14486cbf2d802dd"  # pragma: allowlist secret
_COMPOSITE_TARGET = "configs/composites/target.yaml"
_COMPOSITE_TARGET_14803 = "803057210fa38f67f46dee0128b2003c48a6d93ef196a6bb99309a9d21ca6ec3"  # pragma: allowlist secret
_COMPOSITE_TARGET_HIERARCHY = (  # fmt: skip
    "4865fa387cedf5edb53e443c5e7bd6a2616515e618e6276165845424dfb5dbd5"  # pragma: allowlist secret
)
_INPUTS = MappingProxyType(
    {
        "reports/evidence/14803/protocol.md": (
            "e68d25e3b992ba7c23ff4cc398beae08786aa5b4c7318ec2cab70ff3adc89317"  # pragma: allowlist secret
        ),
        _MANIFEST_14803: (
            "8c012ff2bca93ed1ec9c43ce49bc6ee45818b08d94ee7234f9501fc5256a250f"  # pragma: allowlist secret
        ),
        _SUMMARY_14812: (
            "091d2d5319ab42ffc3581990ace09b4c92725709bb2ebaf1762f36b27d0c5273"  # pragma: allowlist secret
        ),
        _ELIGIBILITY_14812: (
            "8aae23e5990c1c980f7ec3a6c6f672047ed00d735813381fba37babedfa5d571"  # pragma: allowlist secret
        ),
        _READBACK_14813: (
            "b129b18ff77fa8aad1e33ce821603e97144fa84a182a6061d0b3b5c641c34b2e"  # pragma: allowlist secret
        ),
        "reports/evidence/14813/historical.json": (
            "31dcf52870f127098bc1b72ec34c49b0baf8ac15e4d457fc19f98b9c5adb109d"  # pragma: allowlist secret
        ),
        "reports/evidence/14813/controls.json": (
            "c8d5c4ef0782f7320bead544f489011ddaa214b09a9039f73ea3552ae11f928e"  # pragma: allowlist secret
        ),
        "reports/evidence/14782/decisions-979.csv": (
            "2af71ed6a4c0eee0921660d4ef927ac1d2bf48021c15aee90bc26409305098e4"  # pragma: allowlist secret
        ),
        "reports/evidence/14846/dictionary.csv": (
            "6cec3a6b0fa3000d4049e3df40f2f0a5575b505081308fdf9e197c10b5d22006"  # pragma: allowlist secret
        ),
        "configs/reference/iuphar/reviewed-subclasses/v1/manifest.json": (
            "3ed77b58d85d8af035add98847f49231ca3211aeae815f61344c4e742ce5e2ad"  # pragma: allowlist secret
        ),
        "configs/reference/iuphar/v37-offline-l2c/profile-offline.template.json": (
            L2C_PROFILE
        ),
        "configs/reference/iuphar/v37-offline-l2d/profile-offline.template.json": (
            L2D_PROFILE
        ),
        "configs/reference/iuphar/operational-admission.json": (
            "9a174d707a658f29c61aeca72ab526b7dbc50104b4f158486c27759105306014"  # pragma: allowlist secret
        ),
        "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv": (
            FAMILY_SUBCLASS_SOURCE_SHA256
        ),
        "configs/reference/iuphar/rf107-transporter-ion-channel-decisions.csv": (
            "77795bc298ff5ff6dab88ed94b894ee3ee4d1d370ebc16b30cb91ea8e8a06211"  # pragma: allowlist secret
        ),
        _RUNBOOK: _RUNBOOK_CURRENT,
        "src/bioetl/infrastructure/adapters/iuphar/acceptance_receipt.py": (
            "022d7ff2781802cdcc1edc614fc40d01394317a79e5c379271556b6f8f35d9b9"  # pragma: allowlist secret
        ),
        "src/bioetl/infrastructure/adapters/iuphar/_receipt_validation.py": (
            "80112cdd98442b0c67e7fd13cc9e690d469d28146343fded6a967e126023987a"  # pragma: allowlist secret
        ),
        _SNAPSHOT_MODELS: _SNAPSHOT_MODELS_L2D,
        "src/bioetl/infrastructure/adapters/iuphar/admission_policy.py": (
            "3b1d959d59fc49e42bd07336deb81ef50cb6d5a99c660ecb9efcbe6132c89a5c"  # pragma: allowlist secret
        ),
    }
)
_REPIN = MappingProxyType(
    {
        _RUNBOOK: (
            _RUNBOOK_14803,
            _RUNBOOK_CURRENT,
            "RECHECKED_RUNBOOK_APPEND",
        ),
        _SNAPSHOT_MODELS: (
            _SNAPSHOT_MODELS_14803,
            _SNAPSHOT_MODELS_L2D,
            "RECHECKED_L2D_CANDIDATE_REGISTRATION",
        ),
        _COMPOSITE_TARGET: (
            _COMPOSITE_TARGET_14803,
            _COMPOSITE_TARGET_HIERARCHY,
            "RECHECKED_PROTEIN_CLASS_HIERARCHY",
        ),
    }
)
_HISTORIC = (
    "CHEMBL1250349",
    "CHEMBL2311237",
    "CHEMBL4105913",
    "CHEMBL4630804",
    "CHEMBL4680035",
    "CHEMBL5045",
)
_PARENT_HOLD = frozenset(_HISTORIC[:4])
_COLUMNS = (
    "target_id",
    "packet",
    "decision_id",
    "reason",
    "l2d_admission",
    "activation",
    "historical_l2c",
    "bound_decision_sha256",
    "prior_sha256",
    "replay_sha256",
)
_PACKETS = MappingProxyType(
    {
        "Other Protein Target": 496,
        "Enzyme": 366,
        "Receptor": 86,
        "Transporter": 21,
        "Ion Channel": 4,
        "historic": 6,
    }
)
_REASONS = MappingProxyType(
    {
        "RF115_NOT_FROZEN": 497,
        "RF102_FLAGS": 356,
        "RF102_PARENT_HOLD": 123,
        "NO_L2D_REAUTHORIZATION": 2,
        "RF107_FORM_MISMATCH": 1,
    }
)
_BLOCKING = frozenset(
    {
        "RF102_PARENT_HOLD",
        "RF102_FLAGS",
        "RF107_FORM_MISMATCH",
        "NO_L2D_REAUTHORIZATION",
        "RF115_NOT_FROZEN",
    }
)


def digest(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    return sha256(path.read_bytes()).hexdigest()


def confined_path(root: Path, relative: str, *, inside: Path) -> Path:
    """Resolve a relative path and refuse escape from ``inside``."""
    if (
        not relative
        or "\\" in relative
        or ":" in relative
        or any(part in {"", ".", ".."} for part in relative.split("/"))
    ):
        raise ValueError("path escapes allowed root")
    base = (root / inside).resolve()
    path = (root / relative).resolve()
    if (
        not path.is_relative_to(base)
        or path == base
        or path != root.resolve() / relative
    ):
        raise ValueError("path escapes allowed root")
    return path


def _pinned_input_path(root: Path, relative: str) -> Path:
    """Resolve the accepted research runbook independently of live guidance."""
    stored = _RUNBOOK_ARCHIVE if relative == _RUNBOOK else relative
    return confined_path(root, stored, inside=Path())


def _current_input_digest(root: Path, relative: str) -> str:
    path = (
        _pinned_input_path(root, relative) if relative == _RUNBOOK else root / relative
    )
    return digest(path)


def read_pinned(root: Path, relative: str, expected: str) -> bytes:
    """Read a pinned file after checksum verification."""
    path = _pinned_input_path(root, relative)
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != expected:
        raise ValueError(f"checksum mismatch: {relative}")
    return payload


def refuse_hash_swap(root: Path, relative: str, claimed: str) -> None:
    """Refuse a substituted digest even when the claimed bytes are recomputed."""
    actual = _current_input_digest(root, relative)
    if claimed != actual or claimed != _INPUTS.get(relative, actual):
        raise ValueError("hash substitution refused")


def refuse_catalog_correction(root: Path, catalog_sha256: str) -> None:
    """Refuse an unconfirmed catalog rewrite."""
    pinned = digest(
        root / "configs/reference/iuphar/2026.3.1/sources/reviewed/_IUPHAR_family.csv"
    )
    if catalog_sha256 != pinned or pinned != FAMILY_SUBCLASS_SOURCE_SHA256:
        raise ValueError("unconfirmed catalog correction refused")


def refuse_l2d_operation(operation: str) -> None:
    """L2D refuses parent and subclass corrections."""
    request = CorrectionRequest(
        decision_id="l2d-neg",
        profile="L2D",
        operation=operation,
        target_id="CHEMBL4105913",
        component_id="17765",
        taxon="10116",
        accession="D3ZNG3",
        entity="SINGLE PROTEIN",
        snapshot_version="gold-v13",
        previous_class="Enzyme",
        previous_subclasses=frozenset({"Hydrolase"}),
        proposed_class="Enzyme",
        proposed_subclasses=frozenset({"Hydrolase"}),
        supersedes=None,
        rules_version=RULES_VERSION,
        evidence_hash="a" * 64,
        independent_conclusion="probe",
        approvals=frozenset({"write_admission"}),
        iuphar_class="Enzyme",
    )
    verdict = evaluate_correction(request)
    if verdict.allowed or verdict.reason != "REFUSE_L2D_NON_FILL":
        raise ValueError(f"L2D accepted forbidden operation: {operation}")


def activation_for(reason: str, *, identity: str = "MATCHED") -> str:
    """HOLD, form loss, identity change and conflict exclude activation."""
    if identity != "MATCHED" or reason in _BLOCKING:
        return "EXCLUDED"
    return "ELIGIBLE"


def fixture_transition(parent: str) -> dict[str, str]:
    """Independent one-key HOLD fixture. History files are not inputs."""
    if parent == "HOLD":
        reason = "RF102_PARENT_HOLD"
    elif parent == "SUPPORTED":
        reason = "NO_L2D_REAUTHORIZATION"
    else:
        raise ValueError("unknown parent verdict")
    body = {
        "target_id": "CHEMBL4105913",
        "parent": parent,
        "reason": reason,
        "l2d_admission": "DENIED",
        "activation": activation_for(reason),
    }
    body["sha256"] = sha256(canonical_json_bytes(body)).hexdigest()
    return body


def _index(payload: bytes, count: int) -> dict[str, dict[str, str]]:
    _, records = read_csv_records(payload)
    rows = {row["target_id"]: row for row in records}
    if len(rows) != len(records) or len(rows) != count:
        raise ValueError("invalid cohort")
    return rows


def recheck_14803_blobs(root: Path) -> list[dict[str, str]]:
    """Recheck every #14803 blob and name the accounted re-pins."""
    manifest = json.loads(
        read_pinned(
            root,
            _MANIFEST_14803,
            _INPUTS[_MANIFEST_14803],
        )
    )
    rows: list[dict[str, str]] = []
    for relative, expected in sorted(manifest["repo_blob_sha256"].items()):
        actual = _current_input_digest(root, relative)
        if actual == expected:
            status, reason = "MATCH", "PIN_14803"
        elif (
            relative in _REPIN
            and expected == _REPIN[relative][0]
            and actual == (_REPIN[relative][1])
        ):
            status, reason = "REPINNED", _REPIN[relative][2]
        else:
            raise ValueError(f"unaccounted input drift: {relative}")
        rows.append(
            {
                "path": relative,
                "sha256_14803": expected,
                "sha256_current": actual,
                "status": status,
                "reason": reason,
            }
        )
    if len(rows) != 21:
        raise ValueError("incomplete 14803 blob recheck")
    return rows


def _verify_inputs(root: Path) -> None:
    for relative, expected in _INPUTS.items():
        read_pinned(root, relative, expected)
    recheck_14803_blobs(root)
    template = json.loads((root / TEMPLATE).read_bytes())
    if (
        template.get("acceptance") is not None
        or template.get("rules_version") != L2D_CANDIDATE_RULES_VERSION
    ):
        raise ValueError("L2D template is not an unadmitted research candidate")
    for key in ("snapshot", "gold_family_approvals"):
        reference = template[key]
        if not isinstance(reference, dict):
            raise ValueError("invalid template reference")
        confined_path(
            root / TEMPLATE.parent,
            str(reference["path"]),
            inside=Path(),
        )
    l2c = json.loads((root / L2C_TEMPLATE).read_bytes())
    if digest(root / L2C_TEMPLATE) != L2C_PROFILE or l2c.get("acceptance") is not None:
        raise ValueError("historical L2C template drifted")
    if digest(root / TEMPLATE) == L2C_PROFILE:
        raise ValueError("L2D profile reused the L2C hash")


def _rows(root: Path, order: Sequence[str] | None = None) -> list[dict[str, str]]:
    manifest = json.loads(
        read_pinned(
            root,
            _MANIFEST_14803,
            _INPUTS[_MANIFEST_14803],
        )
    )
    eligibility = _index(
        read_pinned(
            root,
            _ELIGIBILITY_14812,
            _INPUTS[_ELIGIBILITY_14812],
        ),
        979,
    )
    readback = _index(
        read_pinned(
            root,
            _READBACK_14813,
            _INPUTS[_READBACK_14813],
        ),
        979,
    )
    summary = json.loads(
        read_pinned(
            root,
            _SUMMARY_14812,
            _INPUTS[_SUMMARY_14812],
        )
    )
    historical = summary["l2c_replay"]["positive"]
    cases = {case["target_id"]: case for case in manifest["cases"]}
    if cases.keys() != eligibility.keys() or eligibility.keys() != readback.keys():
        raise ValueError("cohort mismatch")
    keys = list(order) if order is not None else sorted(cases)
    if set(keys) != set(cases) or len(keys) != 979:
        raise ValueError("incomplete assembly order")
    rows = []
    for key in keys:
        case = cases[key]
        decision = eligibility[key]
        bound = readback[key]
        if (
            decision["l2d_admission"] != "DENIED"
            or bound["l2d_admission"] != "DENIED"
            or decision["reason"] != bound["reason"]
            or decision["decision_id"] != bound["decision_id"]
            or decision["gold_v13_binding"] != "MATCHED"
        ):
            raise ValueError(f"unverified L2D decision for {key}")
        label = historical.get(key, "")
        if (key in _HISTORIC) != bool(label) or (key in _HISTORIC) != (
            case["packet"] == "historic"
        ):
            raise ValueError(f"historical membership mismatch for {key}")
        if key in _PARENT_HOLD and decision["reason"] != "RF102_PARENT_HOLD":
            raise ValueError(f"parent HOLD missing for {key}")
        rows.append(
            {
                "target_id": key,
                "packet": case["packet"],
                "decision_id": decision["decision_id"],
                "reason": decision["reason"],
                "l2d_admission": "DENIED",
                "activation": activation_for(decision["reason"]),
                "historical_l2c": label,
                "bound_decision_sha256": decision["bound_decision_sha256"],
                "prior_sha256": bound["prior_sha256"],
                "replay_sha256": bound["replay_sha256"],
            }
        )
    return rows


def assemble(root: Path, *, reverse: bool = False) -> dict[str, bytes]:
    """Build the research ledger. Reverse order must not change the bytes."""
    _verify_inputs(root)
    manifest = json.loads(
        read_pinned(
            root,
            _MANIFEST_14803,
            _INPUTS[_MANIFEST_14803],
        )
    )
    keys = sorted(
        manifest["cases"],
        key=lambda case: case["target_id"],
        reverse=reverse,
    )
    rows = _rows(root, [case["target_id"] for case in keys])
    rows.sort(key=lambda row: row["target_id"])
    counts = Counter(row["packet"] for row in rows)
    reasons = Counter(row["reason"] for row in rows)
    if counts != _PACKETS or reasons != _REASONS:
        raise ValueError("packet or reason balance drifted")
    if any(row["l2d_admission"] != "DENIED" for row in rows):
        raise ValueError("unexpected L2D grant")
    decisions = canonical_csv_bytes(_COLUMNS, rows)
    rf008 = {
        "acceptance": None,
        "artifact": "rf109_l2d_rf008_input",
        "decisions_sha256": sha256(decisions).hexdigest(),
        "profile_sha256": L2D_PROFILE,
        "qualification": "NOT_RUN",
        "rules_version": L2D_CANDIDATE_RULES_VERSION,
    }
    rf008_bytes = canonical_json_bytes(rf008)
    remainder = [
        {
            "case": "RELEASE_HASH",
            "status": "NOT_ISSUED",
            "reason": "RF008_RECEIPT_ABSENT",
        },
        {
            "case": "CORRECT_RECEIPT_LOAD",
            "status": "NOT_RUN",
            "reason": "RF008_RECEIPT_ABSENT",
        },
        {
            "case": "PHYSICAL_GOLD_V13_REREAD",
            "status": "RECONSTRUCTED",
            "reason": "DELTA_ABSENT_PINNED_14812_14813",
        },
        {
            "case": "INDEPENDENT_STATUS_RECOUNT",
            "status": "HANDOFF",
            "reason": "ISSUE_14805",
        },
        {
            "case": "OPEN_14617",
            "status": "OPEN",
            "reason": "RF103_ADDRESSED_PROJECTION_UNFINISHED",
        },
        {
            "case": "OPEN_14618",
            "status": "OPEN",
            "reason": "RF108_EC_COMPOSITE_UNFINISHED",
        },
        {
            "case": "OPEN_14635",
            "status": "OPEN",
            "reason": "RF116_FIVE_CLASS_GUARD_UNFINISHED",
        },
    ]
    summary = {
        "accepted": 0,
        "base": BASE,
        "builds": 2,
        "catalog": {
            "included": False,
            "issue": 14678,
            "reason": "L2D pins the same snapshot and family source as L2C",
            "sha256": FAMILY_SUBCLASS_SOURCE_SHA256,
        },
        "counts": {
            "checked": 979,
            "denied": 979,
            "historical": 6,
            "packets": dict(_PACKETS),
            "primary_reasons": dict(_REASONS),
        },
        "hashes": {
            "research_profile": L2D_PROFILE,
            "rf008_input": sha256(rf008_bytes).hexdigest(),
            "release_with_receipt": None,
        },
        "historical": {
            key: {
                "l2c": next(
                    row["historical_l2c"] for row in rows if row["target_id"] == key
                ),
                "l2d_admission": "DENIED",
                "reason": next(
                    row["reason"] for row in rows if row["target_id"] == key
                ),
            }
            for key in _HISTORIC
        },
        "input_recheck": recheck_14803_blobs(root),
        "inputs": dict(_INPUTS),
        "issue": ISSUE,
        "parent": PARENT,
        "production_admitted": 0,
        "protocol": PROTOCOL,
        "qualification": "NOT_RUN",
        "release_authorized": False,
        "remainder": remainder,
        "rules_version": L2D_CANDIDATE_RULES_VERSION,
        "runbook_14803_pin": _RUNBOOK_14803,
        "versions": manifest["versions"],
        "scope_checks": {
            "14676": "INCLUDED_CURRENT_KERNEL",
            "14677": "INCLUDED_CURRENT_KERNEL",
            "14678": "NOT_APPLIED_SAME_SNAPSHOT",
        },
        "writes": 0,
    }
    summary_bytes = canonical_json_bytes(summary)
    readme = _readme(summary).encode("utf-8")
    files = {
        "decisions.csv": decisions,
        "rf008-input.json": rf008_bytes,
        "summary.json": summary_bytes,
        "README.md": readme,
    }
    sums = "".join(
        f"{sha256(payload).hexdigest()}  {name}\n" for name, payload in files.items()
    )
    files["SHA256SUMS"] = sums.encode("utf-8")
    return files


def write_evidence(root: Path) -> dict[str, str]:
    """Write two matching builds into the evidence directory."""
    first = assemble(root, reverse=False)
    second = assemble(root, reverse=True)
    if first != second:
        raise ValueError("clean builds diverged")
    folder = root / EVIDENCE
    folder.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, payload in first.items():
        atomic_write_bytes(folder / name, payload, root=root)
        hashes[name] = sha256(payload).hexdigest()
    return hashes


def _readme(summary: Mapping[str, object]) -> str:
    hashes = summary["hashes"]
    assert isinstance(hashes, dict)
    return (
        "# RF-109 · Прогон L2D по протоколу (#14804)\n"
        "\n"
        f"База `{BASE}`. Исследовательский профиль `{L2D_PROFILE}`.\n"
        "Две чистые сборки совпали. Принято 0, отказано 979, остаток ID 0.\n"
        "Исторический L2C закреплён 6/6 по #14812. Для L2D у четырёх ключей\n"
        "действует HOLD родителя, у двух нет повторного разрешения.\n"
        "\n"
        "## Хеши\n"
        "\n"
        f"- исследовательский профиль: `{hashes['research_profile']}`\n"
        f"- вход RF-008: `{hashes['rf008_input']}`\n"
        "- выпуск с квитанцией: не выпущен, квитанция RF-008 отсутствует\n"
        "\n"
        "## Остаток протокола\n"
        "\n"
        "- корректная квитанция и выпускной хеш не имитировались\n"
        "- физическое чтение Gold v13 восстановлено из закреплённых ведомостей\n"
        "- независимый пересчёт статусов передаётся в #14805\n"
        "- открыты #14617, #14618 и #14635\n"
        "\n"
        "Рабочий допуск и исходные таблицы не менялись.\n"
    )


if __name__ == "__main__":
    write_evidence(Path(__file__).resolve().parents[2])
