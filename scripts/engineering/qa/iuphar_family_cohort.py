"""Recreate the registered IUPHAR holdout from a pinned campaign."""

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import csv
import json
import re
import subprocess
import uuid
from deltalake import DeltaTable


def _campaign_locations():
    repo = Path(__file__).resolve().parents[3]
    common = Path(
        subprocess.check_output(
            [
                "git",
                "-C",
                str(repo),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            text=True,
        ).strip()
    ).resolve()
    source = common.parent / "data/campaigns/chembl-target-20261207-v31-xlsx/output"
    destination = repo / "reports/local/qualification-13858-reproduction"
    for path, parent in ((source, common.parent), (destination, repo)):
        if path.resolve() != path or not path.is_relative_to(parent):
            raise ValueError(f"Expected a physically confined campaign path: {path}")
    return source, repo / "configs/reference/iuphar/2026.3.1", destination


def _canonical_json(x):
    return json.dumps(
        x, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str
    ).encode()


def _digest(v):
    return sha256(v).hexdigest()


def _save(out, name, x):
    p = out / name
    if p.resolve() != p:
        raise ValueError(f"Refusing a linked evidence file: {p}")
    p.parent.mkdir(exist_ok=True, parents=True)
    data = _canonical_json(x) + b"\n"
    if p.exists():
        assert p.read_bytes() == data, name
    else:
        p.write_bytes(data)
    return _digest(data)


def _list_value(raw):
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return [raw]
    return raw if isinstance(raw, list) else [raw]


def _taxonomy_key(v):
    return (
        str(int(v))
        if isinstance(v, (float, int)) and not isinstance(v, bool)
        else str(v)
    )


def _reference_indexes(ref):
    refs = json.loads((ref / "targets.json").read_bytes())
    by_acc = defaultdict(list)
    by_gene = defaultdict(list)
    for x in refs:
        for a in x["uniprotIds"]:
            by_acc[a].append(x)
        if x.get("geneSymbol"):
            by_gene[x["geneSymbol"].casefold()].append(x)
    return by_acc, by_gene


def _development_exclusions(ref, silver_rows):
    all_dev = set()
    for d in (
        Path("tests/unit/iuphar_target_class"),
        Path("tests/integration/composite"),
        ref,
    ):
        for p in d.rglob("*"):
            if (
                not p.is_file()
                or p.suffix not in {".py", ".json"}
                or p.name == "targets.json"
            ):
                continue
            all_dev.update(re.findall(rb"\bCHEMBL\d+\b", p.read_bytes()))
    dev = {x.decode() for x in all_dev}
    dev.update(
        json.loads(
            (
                Path(__file__).resolve().parents[3]
                / "reports/evidence/13858/named-development-targets.json"
            ).read_bytes()
        )
    )
    dev_acc = {
        a
        for r in silver_rows
        if r["target_id"] in dev
        for a in _list_value(r["component_accessions"])
    }
    return dev, dev_acc


def _source_terms(r, by_acc, by_gene):
    comp = _list_value(r.get("target_components"))
    acc = _list_value(r.get("component_accessions"))
    genes = set()
    for c in comp:
        if not isinstance(c, dict):
            continue
        for z in c.get("target_component_synonyms") or ():
            if z.get("syn_type") == "GENE_SYMBOL" and z.get("component_synonym"):
                genes.add(z["component_synonym"].casefold())
    exact = {
        (x["targetId"], x["taxonId"], x["name"]): x for a in acc for x in by_acc[a]
    }
    nearby = {
        (x["targetId"], x["taxonId"], x["name"]): x for g in genes for x in by_gene[g]
    }
    return acc, genes, exact, nearby


def _stratum(r, by_acc, by_gene):
    _, _, exact, _ = _source_terms(r, by_acc, by_gene)
    if r["target_type"] != "SINGLE PROTEIN":
        return "supplement_non_single"
    tax = _taxonomy_key(r["taxonomy_id"])
    specific = [x for x in exact.values() if _taxonomy_key(x["taxonId"]) == tax]
    if r["iuphar_match_status"] == "ambiguous":
        return "prior_ambiguous"
    if len({f for x in specific for f in x["familyIds"]}) > 1:
        return "multiple_reference_families"
    if tax not in {"9606", "10090", "10116"}:
        return "rare_taxon"
    if re.search(r"exchanger|subfamily|superfamily", r["pref_name"] or "", re.I):
        return "broad_name"
    if specific:
        return "direct_accession"
    if r["iuphar_target_id"]:
        return "other_prior_provider_identity"
    if r["effective_class"]:
        return "no_provider_id_with_class"
    return "no_provider_id_no_class"


def _eligible_pools(current, silver_rows, dev, dev_acc, by_acc, by_gene):
    pools = defaultdict(list)
    population = Counter()
    eligibility = Counter()
    all_rows = [("gold", r) for r in current] + [
        ("silver", r)
        for r in silver_rows
        if r["target_type"]
        in {"PROTEIN COMPLEX", "PROTEIN COMPLEX GROUP", "PROTEIN-PROTEIN INTERACTION"}
    ]
    for layer, r in all_rows:
        g = _stratum(r, by_acc, by_gene)
        population[g] += 1
        acc = _list_value(r.get("component_accessions"))
        if r["target_id"] in dev or dev_acc.intersection(acc):
            continue
        eligibility[g] += 1
        order = _digest(("bioetl-family-13858-20261207-v1\0" + r["target_id"]).encode())
        pools[g].append((order, layer, r))
    return pools, population, eligibility


def _review_packet(r, token, acc, genes, exact, nearby):
    candidates = {**nearby, **exact}
    provider = [
        {
            k: x.get(k)
            for k in (
                "targetId",
                "taxonId",
                "uniprotIds",
                "geneId",
                "geneSymbol",
                "name",
                "familyIds",
                "familyRows",
                "source_sha256",
            )
        }
        for x in candidates.values()
    ]
    raw_parts = [
        {
            k: c.get(k)
            for k in (
                "component_id",
                "accession",
                "component_type",
                "relationship",
                "component_description",
            )
        }
        for c in _list_value(r.get("target_components"))
        if isinstance(c, dict)
    ]
    return {
        "case": token,
        "subject": {
            "target_id": r["target_id"],
            "type": r["target_type"],
            "taxon": _taxonomy_key(r["taxonomy_id"]),
            "name": r["pref_name"],
            "components": raw_parts,
            "accessions": acc,
            "record_content_hash": r["content_hash"],
        },
        "reference_rows": sorted(
            provider,
            key=lambda v: (
                str(v["targetId"]),
                str(v["taxonId"]),
                str(v["name"]),
            ),
        ),
        "gene_strings": sorted(genes),
    }


def _select_cohort(pools, by_acc, by_gene):
    caps = {
        "direct_accession": 36,
        "no_provider_id_with_class": 6,
        "no_provider_id_no_class": 6,
        "rare_taxon": 6,
        "prior_ambiguous": 6,
        "multiple_reference_families": 6,
        "broad_name": 6,
        "other_prior_provider_identity": 4,
        "supplement_non_single": 6,
    }
    hold_acc = set()
    packet = []
    registry = []
    for group_id, limit in caps.items():
        for _, layer, r in sorted(pools[group_id], key=lambda v: v[0]):
            if sum(e["stratum"] == group_id for e in registry) >= limit:
                break
            acc, genes, exact, nearby = _source_terms(r, by_acc, by_gene)
            if hold_acc.intersection(acc):
                continue
            hold_acc.update(acc)
            token = _digest(("review-13858:" + r["target_id"]).encode())[:18]
            registry.append(
                {
                    "case": token,
                    "target_id": r["target_id"],
                    "layer": layer,
                    "stratum": group_id,
                    "accessions": acc,
                }
            )
            packet.append(_review_packet(r, token, acc, genes, exact, nearby))
    return packet, registry, hold_acc


def main() -> int:
    """Recreate the registered IUPHAR family cohort."""
    root, ref, out = _campaign_locations()
    gold = DeltaTable(root / "gold/chembl/target", version=11)
    silver = DeltaTable(root / "silver/chembl/target", version=22)
    rows = gold.to_pyarrow_table().to_pylist()
    current = [r for r in rows if r["_is_current"] is True]
    assert len({r["target_id"] for r in current}) == len(current) == 9142
    silver_rows = silver.to_pyarrow_table().to_pylist()
    by_acc, by_gene = _reference_indexes(ref)
    dev, dev_acc = _development_exclusions(ref, silver_rows)
    pools, population, eligibility = _eligible_pools(
        current, silver_rows, dev, dev_acc, by_acc, by_gene
    )
    packet, registry, hold_acc = _select_cohort(pools, by_acc, by_gene)
    assert not hold_acc.intersection(dev_acc)
    pack_hash = _save(
        out, "source-packet.json", sorted(packet, key=lambda x: x["case"])
    )
    reg_hash = _save(out, "cohort-registry.json", registry)
    current_sha = _digest(_canonical_json(sorted(r["target_id"] for r in current)))
    manifest = next(
        (root / "control/run_manifest").glob(
            "51bc6620-131d-5af6-b822-42e9fb41a64f.json"
        )
    )
    rules = {
        "precision": "reported for exact family sets by stratum, 95% Wilson interval; 0 assignments gives undefined precision",
        "specificity": "zero wrong component, species, or unsupported exact family assignments in any stratum; any error fails that scope",
        "allow": "for each positive scope require at least 35 assigned in a held-out stratum and lower 95% Wilson precision bound >=0.90; direct coverage >=0.90 on independently labelled direct cases",
        "abstain": "separate abstentions/no reference, common ancestors, contradictory records and ineligible multicomponent subjects; no unproven fills; pools with insufficient positive labels are No-Go",
        "assessment": "two independent blinded source-based annotations before comparison with the algorithm; unresolved disagreement or missing authorization precludes promotion",
        "units": "unique target, disjoint accessions and targets from development; historical and supplemental populations never pooled",
        "local_rule_set": "no versioned positively qualified local assertion list found in merged configuration; candidate uses frozen empty input for this evaluation",
    }
    empty = {"version": "1.0.0", "assertions": []}
    protocol = {
        "version": "1.0.0",
        "code_sha": "a0797bd05a3d6ada0ffee9d945ce22f16e999f3d",
        "run_id": "7088f360-9210-52ea-846f-176b89deacdd",
        "manifest_sha256": _digest(manifest.read_bytes()),
        "gold_uuid": gold.metadata().id,
        "gold_version": 11,
        "silver_uuid": silver.metadata().id,
        "silver_version": 22,
        "gold_rows": len(rows),
        "current": len(current),
        "historical_in_this_current_version": len(rows) - len(current),
        "known_historical_version": 10,
        "silver_rows": len(silver_rows),
        "current_key_sha256": current_sha,
        "source_packet_sha256": pack_hash,
        "registry_sha256": reg_hash,
        "gtopdb": "2026.3.1",
        "graph_sha256": _digest(
            (ref / "sources/reviewed/_IUPHAR_family.csv").read_bytes()
        ),
        "raw_provider_sha256": _digest(
            next(ref.rglob("targets_and_families.csv")).read_bytes()
        ),
        "profile_sha256": _digest((ref / "profile-gold-family-v3.1.json").read_bytes()),
        "population": dict(population),
        "eligible": dict(eligibility),
        "selected": dict(Counter(r["stratum"] for r in registry)),
        "target_and_accession_development_exclusions": len(dev),
        "closed_vs_dev_accession_overlap": len(hold_acc & dev_acc),
        "rules": rules,
        "candidate_input_sha256": _save(out, "candidate-assertions.json", empty),
        "chembl_release": "27 pinned run inputs including 23 Bronze batches; numeric upstream release not recorded by this manifest",
    }
    ps = _save(out, "protocol.json", protocol)
    print(
        ps,
        reg_hash,
        pack_hash,
        len(registry),
        json.dumps(protocol["population"]),
        json.dumps(protocol["selected"]),
        protocol["raw_provider_sha256"],
        protocol["graph_sha256"],
        protocol["manifest_sha256"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
