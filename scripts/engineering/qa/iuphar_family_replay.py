"""Replay the fixed, blinded IUPHAR family evidence package."""

import json
import hashlib
from pathlib import Path
from collections import Counter
import pyarrow.parquet as pq
from bioetl.infrastructure.adapters.iuphar import load_profile
from bioetl.infrastructure.adapters.iuphar.adapter_inputs import adapt_inputs
from bioetl.domain.entities.target_classification_boundary import (
    TargetClassificationInput,
)
from iuphar_target_class.models import RunProvenance
from iuphar_target_class.pipeline import classify_batch
from iuphar_target_class.family_candidates import (
    parse_family_assertions,
    render_family_candidate_companion,
)
from iuphar_target_class.identity_channels import strip_classifier_owned_fields


def main() -> int:
    """Replay the sealed IUPHAR family candidate."""
    q = Path(__file__).resolve().parents[3] / "reports/evidence/13858"
    release = "769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716"
    p = load_profile(
        Path("configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json"),
        release,
        require_acceptance=True,
    )
    regs = json.loads((q / "cohort-registry.json").read_bytes())
    byid = {r["target_id"]: r["case"] for r in regs}
    heldout = pq.read_table(q / "heldout-business.parquet")
    inputs = [
        TargetClassificationInput(
            byid[r["target_id"]], strip_classifier_owned_fields(r)
        )
        for r in heldout.to_pylist()
    ]
    for r in json.loads((q / "supplemental-blind-source.json").read_bytes()):
        s = r["subject"]
        inputs.append(
            TargetClassificationInput(
                r["case"],
                {
                    "target_id": s["target_id"],
                    "pref_name": s["name"],
                    "target_type": s["type"],
                    "taxonomy_id": 9606,
                    "target_components": s["components"],
                    "component_accessions": s["accessions"],
                },
            )
        )
    prov = RunProvenance(
        p.snapshot.snapshot.snapshot_id,
        p.normalization_version,
        p.rules_version,
        p.classification_schema_version,
        p.snapshot.retrieved_at,
        "2026-12-07T16:00:00+00:00",
        matching_policy_version=p.matching_policy_version,
    )
    content = (q / "candidate-assertions.json").read_bytes()
    assertions = parse_family_assertions(
        content, expected_sha256=hashlib.sha256(content).hexdigest()
    )

    def run():
        raw, skipped = adapt_inputs(
            tuple(inputs), p, include_detail=True, include_extended=False
        )
        batch = classify_batch(
            tuple(raw),
            snapshot=p.snapshot.snapshot,
            provenance=prov,
            run_id="blinded-validation-candidate-v1",
            extended_reference=p.extended_reference,
            require_extended_reference=p.extended_reference is not None,
        )
        result = json.loads(
            render_family_candidate_companion(batch, p.snapshot.snapshot, assertions)
        )
        output = {}
        for r in result["rows"]:
            paths = r.get("paths", [])
            out = {
                "status": r["status"],
                "level": r.get("level"),
                "family_ids": sorted({str(x["family_id"]) for x in paths}),
                "reason": r.get("reason"),
                "row": r,
            }
            output[r["input_row_id"]] = out
        for k, rec in skipped.items():
            output[k] = {
                "status": "out_of_scope"
                if "unsupported_target_type" in rec.diagnostic_codes
                else "unassigned",
                "family_ids": [],
                "reason": rec.diagnostic_codes,
                "diagnostics": rec.diagnostic_codes,
            }
        assert set(output) == {r.input_row_id for r in inputs}, (
            len(output),
            len(inputs),
        )
        return (
            json.dumps(
                output, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
            + "\n"
        ).encode()

    a = run()
    b = run()
    assert a == b
    f = q / "sealed-candidate-output.json"
    assert f.read_bytes() == a, "sealed result differs"
    print(
        "candidate",
        len(json.loads(a)),
        hashlib.sha256(a).hexdigest(),
        Counter(x["status"] for x in json.loads(a).values()),
    )
    for k, x in json.loads(a).items():
        if x.get("diagnostics"):
            print("scope", k, x["diagnostics"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
