"""Reclassify the pinned Gold v21 cohort from Silver v79 and verify two physical copies."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from importlib.machinery import PathFinder, SourceFileLoader
from pathlib import Path

from scripts.engineering.common.repo_paths import (
    confined_io_path,
    read_bytes_confined,
    write_bytes_confined,
)

LAUNCH_ROOT = Path(__file__).resolve().parents[2]

# Public profile and Delta-tree SHA-256 digests recorded before the rehearsal.
BASELINE_PROFILE = "27dea7c3e4f56edf2031ae0ce26ea8f432bc3f82cf87fb0ad8afe8071c6d393b"  # pragma: allowlist secret
GOLD_ID = "78adb08d-7826-4f81-a057-a3dfd55b8cfd"
SILVER_ID = "45e3006f-b5df-4870-b129-1c7b2a2acad8"
POLICY = "hgnc-uniprot-reviewed-target-class-v3"
PROFILE = "target_class_profile_sha256"
LABEL = "effective_class"
RUN_ID = "69e8076d-86bc-4249-a132-d6d685ebd3ce"
RUN_TIME = "2026-12-06T00:00:00+00:00"
SOURCE_TREES = {
    "gold": "2b07bfa4d6bb85f23d862d9adbe45cd07ecccb472adaf557e6ef8f5f110bfa76",  # pragma: allowlist secret
    "silver": "32882cdb364dfba3a3f4492ae2cbda70f93f7fed9449812ebe9833fc7e7acbcc",  # pragma: allowlist secret
}
APPROVALS_SHA256 = "d5c9be10face06e9aa339c8185a97491764bc13fe7a268c3ac0e341757c666ba"  # pragma: allowlist secret
TRPA1_APPROVALS_SHA256 = "b172a2ed38ccdb32a5dbaca9c61d16d6694f3ca795fdfccf42f66cdc8b95eac8"  # pragma: allowlist secret
RELEASES = {APPROVALS_SHA256: ("v3", 323), TRPA1_APPROVALS_SHA256: ("v3.1", 324)}
REVIEW_SHA256 = "b98d94b24b6154be16deec05a724a46f97d109515dee19e1a32429623368dcf7"  # pragma: allowlist secret
APPLICATION = {"local_class", LABEL, "effective_source", "decision_status"}
APPROVAL_KEYS = {
    "target_id",
    "taxon",
    "accession",
    "component_id",
    "rule_id",
    "proposed_class",
    "input_sha256",
    "reference",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as file:
        result = sha256()
        for block in iter(lambda: file.read(2**20), b""):
            result.update(block)
    return result.hexdigest()


def stable(data):
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def plain_path(path):
    path = path.absolute()
    for ancestor in (path, *path.parents):
        if ancestor.is_symlink() or (
            ancestor.exists()
            and getattr(ancestor.stat(), "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"linked/reparse path is not isolated: {ancestor}")
    return path.resolve()


def checked_input(path: Path, roots: tuple[Path, ...]) -> tuple[Path, Path]:
    """Confine operands to a trusted checkout before any reads or directory walks."""
    candidate = path if path.is_absolute() else LAUNCH_ROOT / path
    require(
        ".." not in candidate.parts, "input path must not contain parent references"
    )
    for root in roots:
        if candidate.is_relative_to(root):
            safe = confined_io_path(candidate, root=root)
            require(
                plain_path(candidate) == safe, "input path changed during resolution"
            )
            return safe, root
    raise ValueError(
        "input must be inside the launcher checkout or its selected kernel worktree"
    )


def kernel_root(value: Path) -> Path:
    """Accept the launcher checkout and explicitly registered worktrees of the same project."""
    candidate = value if value.is_absolute() else LAUNCH_ROOT / value
    if candidate == LAUNCH_ROOT:
        return plain_path(LAUNCH_ROOT)
    listed = subprocess.check_output(
        [
            "git",
            "--no-optional-locks",
            "-C",
            str(LAUNCH_ROOT),
            "worktree",
            "list",
            "--porcelain",
            "-z",
        ]
    )
    registered = (
        Path(os.fsdecode(item[9:]))
        for item in listed.split(b"\0")
        if item.startswith(b"worktree ")
    )
    require(
        any(candidate == root for root in registered),
        "kernel must be a registered project worktree",
    )
    return plain_path(candidate)


def new_output(path, protected):
    path = path if path.is_absolute() else LAUNCH_ROOT / path
    path, _ = checked_input(path, (LAUNCH_ROOT / "reports" / "local",))
    protected = [plain_path(p) for p in protected]
    # An isolated report sibling of the source is fine; neither may contain the other.
    require(
        not any(path.is_relative_to(p) or p.is_relative_to(path) for p in protected),
        "output overlaps an input",
    )
    require(
        any(p.name == "local" and p.parent.name == "reports" for p in path.parents),
        "output must be a new reports/local occurrence",
    )
    require(
        not path.exists(), "output already exists; retain it and use a new occurrence"
    )
    return path


def tree_sha(path):
    files = []
    for child in sorted(path.rglob("*")):
        relative = child.relative_to(path).as_posix()
        require(
            not child.is_symlink()
            and not getattr(child.stat(), "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            f"linked file {child}",
        )
        if child.is_file():
            files.append((relative, digest(child)))
    require(files, f"empty source {path}")
    return sha256(stable(files)).hexdigest()


def pinned(path, expected, *, roots=None):
    require(
        isinstance(expected, str) and re.fullmatch("[a-f0-9]{64}", expected),
        "a separately supplied lowercase SHA-256 is required",
    )
    safe, root = checked_input(path, roots or (LAUNCH_ROOT,))
    raw = read_bytes_confined(safe, root=root)
    require(sha256(raw).hexdigest() == expected, f"digest mismatch: {path}")
    return json.loads(raw)


def indexed_approvals(doc):
    require(
        type(doc) is dict
        and type(doc.get("schema_version")) is int
        and doc["schema_version"] == 1,
        "approval schema",
    )
    rows = doc.get("approved")
    require(type(rows) is list and rows, "approved cohort is empty or malformed")
    result = {}
    for row in rows:
        require(
            type(row) is dict
            and set(row) == APPROVAL_KEYS
            and all(isinstance(v, str) and v.strip() for v in row.values()),
            "approval fields",
        )
        require(
            re.fullmatch(r"CHEMBL\d+", row["target_id"], flags=re.ASCII)
            and re.fullmatch("[a-f0-9]{64}", row["input_sha256"]),
            "approval identity or source fingerprint",
        )
        require(row["target_id"] not in result, "duplicate approved target")
        result[row["target_id"]] = row
    require(
        list(result) == sorted(result), "approved target IDs must be in canonical order"
    )
    return result


def review_exceptions(path, pin, *, roots=None):
    if path is None and pin is None:
        return {}
    require(
        path is not None and pin is not None,
        "requires-review ledger and SHA must be supplied together",
    )
    doc = pinned(path, pin, roots=roots)
    require(
        doc.get("schema_version") == 1 and isinstance(doc.get("requires_review"), list),
        "review exception schema",
    )
    result = {}
    for row in doc["requires_review"]:
        require(set(row) == {"target_id", "reason"}, "review exception fields")
        key, code = row["target_id"], row["reason"]
        require(
            re.fullmatch(r"CHEMBL\d+", key, flags=re.ASCII)
            and key not in result
            and re.fullmatch("gold_family(?::[a-z_]+|_class_conflict)", code),
            "review exception identity/reason",
        )
        result[key] = code
    return result


def changed_fields(before, after, equal):
    require(before.keys() == after.keys(), "physical columns changed")
    return {k for k in before if not equal(before[k], after[k])}


def check_transition(before, after, approved, reviews, profile_sha, equal):
    changed = changed_fields(before, after, equal)
    key = before["target_id"]
    if before["_is_current"] is False:
        require(not changed, f"{key}: changed closed version {before['_version']}")
        return "closed"
    require(
        before[PROFILE] == BASELINE_PROFILE and after[PROFILE] == profile_sha,
        f"{key}: profile provenance",
    )
    require(
        {PROFILE, "content_hash"} <= changed, f"{key}: missing profile/hash transition"
    )
    delta = changed - {PROFILE, "content_hash"}
    if key in approved:
        require(
            before[LABEL] is None
            and before["local_class"] is None
            and before["decision_status"] == "unresolved",
            f"{key}: approval would replace a prior decision",
        )
        label = approved[key]["proposed_class"]
        require(
            after[LABEL] == after["local_class"] == label
            and after["effective_source"] == "local_rule"
            and after["decision_status"] == "resolved",
            f"{key}: approval failed or wrong projection",
        )
        require(
            delta <= APPLICATION,
            f"{key}: provider or business drift {delta - APPLICATION}",
        )
        return "newly_classified"
    if key in reviews:
        require(
            before[LABEL] is None
            and after[LABEL] is None
            and before["decision_status"] == "unresolved"
            and after["decision_status"] == "requires_review"
            and delta == {"decision_status"},
            f"{key}: invalid requires-review transition",
        )
        return "newly_requires_review"
    require(not delta, f"{key}: unauthorized transition {sorted(delta)}")
    return "prior_class_preserved" if before[LABEL] is not None else "still_null"


def require_kernel_evidence(result, approved, reviews, tid):
    from iuphar_target_class.stage0.io import canonical_json_bytes

    if tid not in approved and tid not in reviews:
        return None
    files = {f.name: f.payload for f in result.artifacts}
    records = json.loads(files["evidence.json"])
    code = (
        "gold_family:" + approved[tid]["rule_id"] if tid in approved else reviews[tid]
    )
    found = [
        r
        for r in records
        if r["source_id"] == code
        and r["input_row_id"] == result.input_row_id
        and r["evidence_type"] == "local_rule"
    ]
    require(len(found) == 1, f"{tid}: missing or ambiguous runtime evidence {code}")
    if tid in approved:
        row = approved[tid]
        proof = json.loads(found[0]["content"])
        require(
            proof["input_sha256"] == row["input_sha256"] and row in proof["approvals"],
            f"{tid}: approval evidence fingerprint",
        )
        inp = proof["input"]
        require(
            all(
                inp[k] == row[k]
                for k in ("target_id", "accession", "taxon", "component_id")
            ),
            f"{tid}: proof points to another protein",
        )
        require(
            any(
                p["rule_id"] == row["rule_id"]
                and p["proposed_class"] == row["proposed_class"]
                for p in proof["candidates"]
            ),
            f"{tid}: missing recomputed feature match",
        )
        require(
            sha256(canonical_json_bytes(inp)).hexdigest() == row["input_sha256"],
            f"{tid}: recomputed input digest mismatch",
        )
    elif code == "gold_family_class_conflict":
        proof = json.loads(found[0]["content"])
        labels = {
            r["proposed_class"] for r in [*proof["candidates"], *proof["approvals"]]
        }
        require(
            proof["input"]["target_id"] == tid and len(labels) > 1,
            f"{tid}: missing conflicting kernel alternatives",
        )
    else:
        reason = code.removeprefix("gold_family:")
        require(
            found[0]["content"] == tid + ":" + reason,
            f"{tid}: review witness does not identify the conflicting input",
        )
    return found[0]


def open_inputs(gold, silver):
    from deltalake import DeltaTable

    from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
    from bioetl.infrastructure.storage.target_migration_row_ops import by_id

    gd, sd = DeltaTable(str(gold)), DeltaTable(str(silver))
    require(
        (gd.version(), gd.metadata().id) == (21, GOLD_ID),
        "expected frozen Gold v21 table UUID",
    )
    require(
        (sd.version(), sd.metadata().id) == (79, SILVER_ID),
        "expected frozen Silver v79 table UUID",
    )
    grows = by_id(read_delta_records(gd))
    sc = read_delta_records(sd, columns=["target_id", PROFILE, LABEL])
    sids = [row["target_id"] for row in sc]
    require(
        len(sc) == len(set(sids)) == 10714
        and sum(row[LABEL] is None for row in sc) == 1114,
        "Silver v79 cohort",
    )
    require(all(row[PROFILE] == BASELINE_PROFILE for row in sc), "Silver profile")
    current = [r for r in grows.values() if r["_is_current"]]
    require(
        (
            len(current),
            len(grows) - len(current),
            sum(r[LABEL] is not None for r in current),
        )
        == (9142, 37, 8377),
        "Gold v21 cohort",
    )
    require(
        all(r[PROFILE] == BASELINE_PROFILE for r in current), "Gold current profile"
    )
    require(
        {r["target_id"] for r in current} <= set(sids), "Gold missing Silver evidence"
    )
    return gd, sd, grows


class _PinnedSourceLoader(SourceFileLoader):
    """Compile the same immutable Git archive bytes recorded in the report."""

    def __init__(self, name, path, source):
        super().__init__(name, path)
        self.source = source
        self.sha256 = sha256(source).hexdigest()

    def get_code(self, fullname):
        require(fullname == self.name, "runtime module name differs from the import")
        return self.source_to_code(self.source, self.path)


class _KernelImports:
    def __init__(self, repo, revision):
        self.repo = repo
        archive = subprocess.check_output(
            [
                "git",
                "archive",
                "--format=tar",
                "HEAD",
                "--",
                "src/bioetl",
                "src/iuphar_target_class",
            ],
            cwd=repo,
        )
        with tarfile.open(fileobj=io.BytesIO(archive)) as packed:
            require(
                packed.pax_headers.get("comment") == revision,
                "Git archive commit differs from the expected runtime revision",
            )
            self.sources = {
                entry.name: packed.extractfile(entry).read()
                for entry in packed
                if entry.isfile() and entry.name.endswith(".py")
            }

    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] not in {"bioetl", "iuphar_target_class"}:
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        require(spec is not None, f"runtime module unavailable: {fullname}")
        if spec.origin is None and spec.submodule_search_locations is not None:
            return spec
        source = Path(spec.origin).resolve()
        require(
            source.is_relative_to(self.repo / "src"),
            f"foreign runtime module: {fullname}",
        )
        key = source.relative_to(self.repo).as_posix()
        require(
            key in self.sources,
            f"runtime module absent from the pinned revision: {fullname}",
        )
        spec.loader = _PinnedSourceLoader(fullname, str(source), self.sources[key])
        return spec


@contextmanager
def _pinned_kernel_imports(repo, revision):
    require(
        not any(
            name.partition(".")[0] in {"bioetl", "iuphar_target_class"}
            for name in sys.modules
        ),
        "the Gold rehearsal requires a fresh interpreter for pinned runtime imports",
    )
    finder = _KernelImports(repo, revision)
    sys.meta_path.insert(0, finder)
    try:
        yield
    finally:
        sys.meta_path.remove(finder)


def verified_modules(repo):
    paths = {}
    for name, module in sorted(sys.modules.copy().items()):
        if name.split(".")[0] not in {"bioetl", "iuphar_target_class"}:
            continue
        source = getattr(module, "__file__", None)
        if source:
            path = Path(source).resolve()
            require(
                path.is_relative_to(repo / "src"),
                f"foreign runtime module {name}: {path}",
            )
            if name.startswith(
                ("iuphar_target_class.", "bioetl.infrastructure.adapters.iuphar.")
            ) or name in {
                "bioetl.infrastructure.storage.target_migration_classification_checks",
                "bioetl.infrastructure.storage.target_migration_physical",
                "bioetl.infrastructure.storage.target_migration_row_ops",
            }:
                loader = module.__spec__.loader
                require(
                    isinstance(loader, _PinnedSourceLoader),
                    f"unverified runtime module: {name}",
                )
                paths[name] = (path.relative_to(repo).as_posix(), loader.sha256)
    return paths


def classify(repo, sd, grows, args, approved, reviews):
    from bioetl.infrastructure.adapters.iuphar.acceptance_receipt import load_profile
    from bioetl.infrastructure.adapters.iuphar.adapter import (
        IupharTargetClassificationAdapter,
    )
    from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        classification_fields,
        classification_input,
    )

    profile = load_profile(args.profile, args.profile_sha256, require_acceptance=True)
    require(
        profile.matching_policy_version == POLICY
        and profile.profile_sha256 == args.profile_sha256
        and profile.acceptance_sha256,
        "admitted v3 profile required",
    )
    bound = [asdict(a) for a in profile.snapshot.snapshot.gold_family_approvals]
    require(
        sorted(map(stable, bound)) == sorted(map(stable, approved.values())),
        "runtime approval set differs from supplied ledger",
    )
    fields = classification_fields("3.1.0")
    adapter = IupharTargetClassificationAdapter(profile, table_contract="3.1.0")
    current = {r["target_id"] for r in grows.values() if r["_is_current"]}
    null_ids = {
        r["target_id"] for r in grows.values() if r["_is_current"] and r[LABEL] is None
    }
    require(
        approved.keys() <= null_ids
        and reviews.keys() <= null_ids
        and not approved.keys() & reviews.keys(),
        "approved/review ledger outside Gold null cohort",
    )
    projections, evidence = {}, {}
    for row in read_delta_records(sd):
        tid = row["target_id"]
        if tid not in current:
            continue
        result = adapter.classify_record(
            classification_input(row, fields),
            input_row_id="candidate:" + tid,
            run_id=RUN_ID,
            run_started_at=RUN_TIME,
        )
        projection = dict(result.projection)
        require(
            set(projection) == set(fields)
            and projection[PROFILE] == args.profile_sha256,
            f"{tid}: kernel projection schema/profile",
        )
        projections[tid] = projection
        item = require_kernel_evidence(result, approved, reviews, tid)
        if item is not None:
            evidence[tid] = item
    require(
        projections.keys() == current
        and evidence.keys() == approved.keys() | reviews.keys(),
        "incomplete direct runtime classification",
    )
    modules = verified_modules(repo)
    for mod in (
        "iuphar_target_class.pipeline",
        "iuphar_target_class.gold_family_policy",
        "iuphar_target_class.primary_component",
        "iuphar_target_class.gold_cohort_rules",
        "bioetl.infrastructure.adapters.iuphar.adapter",
        "bioetl.infrastructure.adapters.iuphar.acceptance_receipt",
    ):
        require(mod in modules, "active runtime implementation not proven: " + mod)
    return projections, evidence, modules, profile.acceptance_sha256


def verify_revision(repo, expected):
    """Read the checked-out commit and the state of kernel, adapter and hash-policy inputs."""
    require(
        bool(re.fullmatch("[a-f0-9]{40}", expected)),
        "an independently known full Git commit is required",
    )
    command = ["git", "--no-optional-locks", "-C", str(repo)]
    actual = subprocess.check_output(
        [*command, "rev-parse", "--verify", "HEAD"], text=True
    ).strip()
    require(
        actual == expected,
        f"runtime revision changed: expected {expected}, found {actual}",
    )
    surface = subprocess.check_output(
        [
            *command,
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
            "--",
            "src/iuphar_target_class",
            "src/bioetl",
            "configs/entities/chembl/target.yaml",
        ],
        text=True,
    )
    require(
        not surface.strip(),
        "tracked runtime or Gold hash-policy inputs differ from the expected commit",
    )
    return actual


def one_copy(args, out, pinned_sources, approved, reviews, iteration):
    import yaml
    from deltalake import DeltaTable

    from bioetl.domain.normalization.profiles.chembl_target_classification import (
        target_v31_normalization_profile,
    )
    from bioetl.infrastructure.storage.delta.table_ops import read_delta_records
    from bioetl.infrastructure.storage.target_migration_classification_checks import (
        classification_fields,
    )
    from bioetl.infrastructure.storage.target_migration_physical import _write_layer
    from bioetl.infrastructure.storage.target_migration_row_ops import (
        by_id,
        same_values,
        scoped_target_hash,
    )

    starting_revision = verify_revision(args.repo, args.expected_revision)
    gd, sd, grows = pinned_sources
    projections, evidence, modules, receipt = classify(
        args.repo, sd, grows, args, approved, reviews
    )
    fields = classification_fields("3.1.0")
    config = yaml.safe_load(
        (args.repo / "configs/entities/chembl/target.yaml").read_bytes()
    )
    hash_fields = tuple(
        dict.fromkeys(
            [*config["hash_policy"]["hash_policy"]["include_fields"], *fields]
        )
    )
    norm = target_v31_normalization_profile()
    wanted = []
    for row in grows.values():
        r = dict(row)
        if row["_is_current"]:
            r.update(projections[row["target_id"]])
            require(
                row["content_hash"] == scoped_target_hash(row, hash_fields, norm),
                f"{row['target_id']}: original hash scope mismatch",
            )
            r["content_hash"] = scoped_target_hash(r, hash_fields, norm)
        wanted.append(r)
    occurrence = out / f"run-{iteration}"
    occurrence.mkdir()
    physical = occurrence / "gold"
    # Production writer clones all Delta history before overwriting the new destination.
    _write_layer(
        physical, args.gold, wanted, fields, refresh_v31=True, source_profile="V31"
    )
    del wanted
    now, historical = DeltaTable(str(physical)), DeltaTable(str(physical), version=21)
    require(
        (now.version(), now.metadata().id) == (22, GOLD_ID), "candidate version/UUID"
    )
    require(now.schema().to_json() == gd.schema().to_json(), "physical schema changed")
    after = by_id(read_delta_records(now))
    previous = by_id(read_delta_records(historical))
    require(
        after.keys() == grows.keys() == previous.keys(), "physical SCD row set changed"
    )
    counts, ledger = Counter(), []
    for key, before in sorted(grows.items()):
        r = after[key]
        require(
            same_values(dict(before), dict(previous[key])),
            f"{key}: old time travel differs",
        )
        status = check_transition(
            before, r, approved, reviews, args.profile_sha256, same_values
        )
        counts[status] += 1
        if r["_is_current"]:
            require(
                {f: r[f] for f in fields} == projections[key[0]],
                f"{key}: persisted vs actual kernel projection",
            )
            require(
                r["content_hash"] == scoped_target_hash(r, hash_fields, norm),
                f"{key}: wrong persisted hash",
            )
        ledger.append(
            {
                "target_id": key[0],
                "version": key[1],
                "outcome": status,
                "projection": {f: r[f] for f in fields},
                "content_hash": r["content_hash"],
            }
        )
    for key, n in {
        "closed": 37,
        "prior_class_preserved": 8377,
        "newly_classified": len(approved),
        "newly_requires_review": len(reviews),
        "still_null": 765 - len(approved) - len(reviews),
    }.items():
        require(counts[key] == n, f"readback count mismatch: {key}")
    for file, obj in [
        ("readback.json", ledger),
        ("kernel-evidence.json", evidence),
        ("runtime-source.json", modules),
    ]:
        write_bytes_confined(occurrence / file, stable(obj), root=out)
    return {
        "counts": dict(counts),
        "revision_before": starting_revision,
        "revision_after": verify_revision(args.repo, args.expected_revision),
        "semantic_sha256": digest(occurrence / "readback.json"),
        "kernel_evidence_sha256": digest(occurrence / "kernel-evidence.json"),
        "runtime_source_sha256": digest(occurrence / "runtime-source.json"),
        "accepted_receipt_sha256": receipt,
        "gold_version": 22,
        "physical_table_id": GOLD_ID,
    }


def verify_portable(report):
    """Validate the path-free, aggregate report that can be checked into version control."""
    expected = {
        "schema_version": 1,
        "gold_uuid": GOLD_ID,
        "silver_uuid": SILVER_ID,
        "gold_version": 21,
        "silver_version": 79,
        "gold_current": 9142,
        "gold_closed": 37,
        "previously_classified": 8377,
        "previously_null": 765,
        "source_trees": SOURCE_TREES,
        "baseline_profile_sha256": BASELINE_PROFILE,
    }
    require(
        all(report.get(k) == v for k, v in expected.items()),
        "portable baseline mismatch",
    )
    if report.get("status") == "BASELINE_VERIFIED_V3_NOT_RUN":
        require(
            report.keys() == expected.keys() | {"status"}, "unexpected baseline fields"
        )
        return
    registry_pin = report.get("approved_sha256")
    require(
        isinstance(registry_pin, str) and registry_pin in RELEASES,
        "unrecognized Gold registry",
    )
    version, count = RELEASES[registry_pin]
    actual = {
        "status": "REHEARSAL_PASS",
        "classified_after": 8377 + count,
        "null_after": 765 - count,
        "approved_sha256": registry_pin,
        "denominator": 9142,
        "minimum_new_for_95_percent": 308,
        "review_exceptions_sha256": REVIEW_SHA256,
    }
    require(
        all(report.get(k) == v for k, v in actual.items()),
        "portable v3 results mismatch",
    )
    require(
        report.keys()
        == expected.keys()
        | actual.keys()
        | {"source_revision", "profile_sha256", "run_1", "run_2"},
        "unexpected portable report fields",
    )
    require(
        re.fullmatch("[0-9a-f]{64}", report["profile_sha256"])
        and report["run_1"] == report["run_2"],
        "profile digest or repeat mismatch",
    )
    run = report["run_1"]
    release_profile = (
        LAUNCH_ROOT
        / f"configs/reference/iuphar/2026.3.1/profile-gold-family-{version}.json"
    ).read_bytes()
    require(
        sha256(release_profile).hexdigest() == report["profile_sha256"]
        and json.loads(release_profile)["acceptance"]["sha256"]
        == run["accepted_receipt_sha256"],
        "portable report does not match the released profile and acceptance receipt",
    )
    hashes = {
        "semantic_sha256",
        "kernel_evidence_sha256",
        "runtime_source_sha256",
        "accepted_receipt_sha256",
    }
    require(
        run.keys()
        == hashes
        | {
            "counts",
            "physical_table_id",
            "gold_version",
            "revision_before",
            "revision_after",
        }
        and re.fullmatch("[a-f0-9]{40}", report["source_revision"])
        and run["revision_before"] == run["revision_after"] == report["source_revision"]
        and all(re.fullmatch("[0-9a-f]{64}", run[k]) for k in hashes)
        and run["physical_table_id"] == GOLD_ID
        and run["gold_version"] == 22,
        "invalid portable readback provenance",
    )
    require(
        run["counts"]
        == {
            "closed": 37,
            "prior_class_preserved": 8377,
            "newly_classified": count,
            "newly_requires_review": 1,
            "still_null": 765 - count - 1,
        },
        "incorrect readback counts",
    )


def parse_args(argv: list[str] | None):
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="mode", required=True)
    verify = commands.add_parser(
        "verify-report", help="Check the portable report without Delta inputs."
    )
    verify.add_argument("--report", type=Path, required=True)
    for mode in ("baseline", "rehearse"):
        command = commands.add_parser(mode)
        command.add_argument("--repo", type=Path, default=Path.cwd())
        for name in ("gold", "silver", "out"):
            command.add_argument("--" + name, type=Path, required=True)
        if mode == "rehearse":
            command.add_argument("--expected-revision", required=True)
            command.add_argument("--profile", type=Path, required=True)
            command.add_argument("--profile-sha256", required=True)
        else:
            command.set_defaults(profile=None, profile_sha256=None)
        command.add_argument("--approvals", type=Path)
        command.add_argument("--review-exceptions", type=Path)
    return p.parse_args(argv)


def rehearsal(args):
    args.repo = kernel_root(args.repo)
    roots = (LAUNCH_ROOT, args.repo)
    if args.mode == "rehearse":
        verify_revision(args.repo, args.expected_revision)
        scope = args.repo / "data/iuphar_target_class/gold-qualification"
        args.review_exceptions = (
            args.review_exceptions or scope / "rehearsal/review-exceptions.json"
        )
        args.profile, _ = checked_input(args.profile, roots)
        candidate = pinned(args.profile, args.profile_sha256, roots=roots)
        registry_pin = candidate["gold_family_approvals"]["sha256"]
        require(registry_pin in RELEASES, "unrecognized Gold registry")
        version, count = RELEASES[registry_pin]
        args.approvals = args.approvals or args.profile.with_name(
            f"gold-family-approvals-{version}.json"
        )
        args.approvals, _ = checked_input(args.approvals, roots)
        args.review_exceptions, _ = checked_input(args.review_exceptions, roots)
    args.gold, _ = checked_input(args.gold, roots)
    args.silver, _ = checked_input(args.silver, roots)
    sys.path.insert(0, str(args.repo / "src"))
    out = new_output(
        args.out,
        [
            args.gold,
            args.silver,
            *[v for v in (args.profile, args.approvals, args.review_exceptions) if v],
        ],
    )
    before = {"gold": tree_sha(args.gold), "silver": tree_sha(args.silver)}
    require(before == SOURCE_TREES, "source file trees differ from frozen v21/v79")
    sources = open_inputs(args.gold, args.silver)
    out.mkdir(parents=True)
    report = {
        "schema_version": 1,
        "source_trees": before,
        "gold_uuid": GOLD_ID,
        "silver_uuid": SILVER_ID,
        "baseline_profile_sha256": BASELINE_PROFILE,
        "gold_version": 21,
        "silver_version": 79,
        "gold_current": 9142,
        "gold_closed": 37,
        "previously_classified": 8377,
        "previously_null": 765,
    }
    if args.mode == "baseline":
        report["status"] = "BASELINE_VERIFIED_V3_NOT_RUN"
    else:
        pinned(args.profile, args.profile_sha256, roots=roots)
        approved = indexed_approvals(pinned(args.approvals, registry_pin, roots=roots))
        reviews = review_exceptions(args.review_exceptions, REVIEW_SHA256, roots=roots)
        require(len(approved) == count, "unexpected number of reviewed Gold approvals")
        first = one_copy(args, out, sources, approved, reviews, 1)
        second = one_copy(args, out, sources, approved, reviews, 2)
        require(first == second, "independent runs differ")
        for path, pin in (
            (args.profile, args.profile_sha256),
            (args.approvals, registry_pin),
            (args.review_exceptions, REVIEW_SHA256),
        ):
            pinned(path, pin, roots=roots)
        report.update(
            status="REHEARSAL_PASS",
            profile_sha256=args.profile_sha256,
            approved_sha256=registry_pin,
            review_exceptions_sha256=REVIEW_SHA256,
            source_revision=args.expected_revision,
            classified_after=8377 + len(approved),
            null_after=765 - len(approved),
            denominator=9142,
            minimum_new_for_95_percent=308,
            run_1=first,
            run_2=second,
        )
    require(
        before == {"gold": tree_sha(args.gold), "silver": tree_sha(args.silver)},
        "original source bytes changed during run",
    )
    verify_portable(report)
    write_bytes_confined(
        out / "result.json",
        (
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode(),
        root=LAUNCH_ROOT / "reports" / "local",
    )
    sys.stdout.write(json.dumps(report, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.mode == "verify-report":
            safe, root = checked_input(args.report, (LAUNCH_ROOT,))
            verify_portable(json.loads(read_bytes_confined(safe, root=root)))
        elif args.mode == "rehearse":
            repo = kernel_root(args.repo)
            verify_revision(repo, args.expected_revision)
            with _pinned_kernel_imports(repo, args.expected_revision):
                rehearsal(args)
        else:
            rehearsal(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.stderr.write(f"Gold rehearsal: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
