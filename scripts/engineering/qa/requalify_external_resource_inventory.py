"""Materialize an explicitly reviewed source delta; never infer runtime qualification.

The review pins both its input catalog and target source to immutable Git commits.
Unchanged definitions are reused. Changed files and expressions require explicit
decisions, and the original independent acquisition census remains authoritative.
"""

from __future__ import annotations

import argparse
import ast
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess
from typing import Any, cast

from scripts.engineering.qa import external_resource_inventory as inventory
from scripts.engineering.ci.test_telemetry_provenance import require_published_ancestor


@dataclass
class Snapshot:
    """Actual Git objects, never a checkout alias or caller-provided hashes."""

    commit: str
    tree: str
    sources: dict[str, bytes]
    blobs: dict[str, inventory.SourceBlob]


def _git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root, input=data)


def _snapshot(root: Path, commit: str) -> Snapshot:
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise ValueError("Review requires full immutable commit IDs")
    require_published_ancestor(root, commit)
    entries = _git(root, "ls-tree", "-rz", commit, "--", "src/bioetl").split(b"\0")
    oids: dict[str, str] = {}
    for entry in filter(None, entries):
        meta, source_path = entry.split(b"\t", 1)
        if source_path.endswith(b".py"):
            oids[source_path.decode()] = meta.decode().split()[2]
    raw = _git(
        root,
        "cat-file",
        "--batch",
        data="".join(f"{v}\n" for v in oids.values()).encode(),
    )
    sources: dict[str, bytes] = {}
    blobs: dict[str, inventory.SourceBlob] = {}
    offset = 0
    for relative_path, oid in oids.items():
        end = raw.index(b"\n", offset)
        actual_oid, kind, size = raw[offset:end].decode().split()
        if actual_oid != oid or kind != "blob":
            raise ValueError("Invalid source object")
        offset = end + 1
        content = raw[offset : offset + int(size)]
        offset += int(size) + 1
        sources[relative_path] = content
        blobs[relative_path] = inventory.SourceBlob(
            oid, hashlib.sha256(content).hexdigest()
        )
    return Snapshot(
        commit,
        _git(root, "rev-parse", f"{commit}^{{tree}}").decode().strip(),
        sources,
        blobs,
    )


def _catalog(root: Path, commit: str) -> dict[str, Any]:
    _snapshot(
        root, commit
    )  # Reject symbolic/unreachable references before Git path reads.
    payload = cast(
        dict[str, Any],
        json.loads(_git(root, "show", f"{commit}:{inventory.CATALOG.as_posix()}")),
    )
    if "resource_parts" not in payload:
        return payload
    rows = []
    for part in payload.pop("resource_parts"):
        path = Path(part["file"])
        if path.parent != inventory.CATALOG.with_suffix(""):
            raise ValueError("Catalog part outside canonical directory")
        data = _git(root, "show", f"{commit}:{path.as_posix()}")
        if hashlib.sha256(data).hexdigest() != part["sha256"]:
            raise ValueError("Pinned catalog part digest mismatch")
        batch = json.loads(data)["resources"]
        if len(batch) != part["resource_count"]:
            raise ValueError("Pinned catalog part count mismatch")
        rows.extend(batch)
    payload["resources"] = rows
    return payload


def _scope(tree: ast.AST, line: int) -> str:
    scopes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.lineno <= line <= (node.end_lineno or node.lineno)
    ]
    return ".".join(n.name for n in sorted(scopes, key=lambda n: n.lineno))


def _locate(snapshot: Snapshot, selector: dict[str, Any]) -> dict[str, Any]:
    path = selector["file"]
    tree = ast.parse(snapshot.sources[path])
    provenance = {
        "source_commit": snapshot.commit,
        "source_blob": snapshot.blobs[path].oid,
        "content_sha256": snapshot.blobs[path].sha256,
    }
    if "segment" in selector:
        lines = [
            i
            for i, text in enumerate(snapshot.sources[path].decode().splitlines(), 1)
            if text.strip() == selector["segment"]
            and _scope(tree, i) == selector["scope"]
        ]
        if len(lines) != 1:
            raise ValueError(f"Ambiguous or missing reviewed binding: {selector}")
        return {
            **provenance,
            "file": path,
            "line": lines[0],
            "source_segment": selector["segment"],
        }
    nodes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and _scope(tree, node.lineno) == selector["scope"]
        and ast.unparse(node.func) == selector["call"]
    ]
    if "expression" in selector:
        nodes = [n for n in nodes if ast.unparse(n) == selector["expression"]]
    if "line" in selector:
        nodes = [
            n
            for n in nodes
            if type(selector["line"]) is int and n.lineno == selector["line"]
        ]
    if len(nodes) != 1:
        raise ValueError(f"Ambiguous or missing reviewed acquisition: {selector}")
    node = nodes[0]
    return {
        **provenance,
        "file": path,
        "line": node.lineno,
        "expression": ast.unparse(node),
        "call": ast.unparse(node.func),
        "creator": selector["scope"],
        "creation_mode": "call",
        "context_manager": _used_as_context_manager(tree, node),
    }


def _used_as_context_manager(tree: ast.AST, node: ast.Call) -> bool:
    return any(
        item.context_expr is node
        for statement in ast.walk(tree)
        if isinstance(statement, (ast.With, ast.AsyncWith))
        for item in statement.items
    )


def _relocate(
    ref: dict[str, Any],
    old: Snapshot,
    new: Snapshot,
    replacements: dict[str, str],
    segment_replacements: dict[str, str],
    reviewed_line: int | None = None,
) -> None:
    path, line = ref["file"], ref["line"]
    old_tree, new_tree = ast.parse(old.sources[path]), ast.parse(new.sources[path])
    scope = _scope(old_tree, line)
    if "expression" in ref:
        candidates = _expression_candidates(ref, new_tree, scope, replacements)
    else:
        candidates = _segment_candidates(
            ref,
            old.sources[path],
            new.sources[path],
            new_tree,
            scope,
            segment_replacements,
        )
    if reviewed_line is not None:
        candidates = [line for line in candidates if line == reviewed_line]
    if len(candidates) != 1:
        raise ValueError(
            f"Reference relocation needs an explicit unambiguous review: {path}:{line}"
        )
    ref["line"] = candidates[0]
    if "context_manager" in ref and ref.get("creation_mode", "call") == "call":
        ref["context_manager"] = any(
            _used_as_context_manager(new_tree, node)
            for node in ast.walk(new_tree)
            if isinstance(node, ast.Call)
            and node.lineno == ref["line"]
            and ast.unparse(node) == ref["expression"]
        )
    if "source_segment" in ref:
        ref["source_segment"] = (
            new.sources[path].decode().splitlines()[ref["line"] - 1].strip()
        )


def _expression_candidates(
    ref: dict[str, Any],
    tree: ast.AST,
    scope: str,
    replacements: dict[str, str],
) -> list[int]:
    expression = replacements.get(ref["expression"], ref["expression"])
    kinds = {
        "call": (ast.Call,),
        "callback-reference": (ast.Name, ast.Attribute),
        "callback": (ast.FunctionDef, ast.AsyncFunctionDef),
    }
    creation_mode = ref.get("creation_mode", "call")
    if creation_mode not in kinds:
        raise ValueError(f"Unsupported reference creation mode: {creation_mode}")
    candidates = []
    for node in ast.walk(tree):
        if (
            not isinstance(node, kinds[creation_mode])
            or ast.unparse(node) != expression
        ):
            continue
        node_line = getattr(node, "lineno", None)
        if isinstance(node_line, int) and _scope(tree, node_line) == scope:
            candidates.append(node_line)
    ref["expression"] = expression
    return candidates


def _segment_candidates(
    ref: dict[str, Any],
    old_source: bytes,
    new_source: bytes,
    new_tree: ast.AST,
    scope: str,
    replacements: dict[str, str],
) -> list[int]:
    line = ref["line"]
    segment = ref.get(
        "source_segment", old_source.decode().splitlines()[line - 1].strip()
    )
    segment = replacements.get(segment, segment)
    return [
        index
        for index, text in enumerate(new_source.decode().splitlines(), 1)
        if text.strip() == segment and _scope(new_tree, index) == scope
    ]


def _validate_review_schema(review: dict[str, Any]) -> None:
    allowed = {
        "schema_version",
        "catalog_ref",
        "source_ref",
        "source_reviews",
        "expression_updates",
        "segment_updates",
        "line_updates",
        "reference_moves",
        "exclusion_moves",
        "promoted_exclusions",
        "operation_alias_moves",
        "resource_updates",
        "additional_bindings",
        "additional_sites",
        "refresh_shutdown_coordinates",
        "shutdown_site_moves",
        "shutdown_contract_updates",
        "new_resources",
        "new_exclusions",
    }
    if review["schema_version"] != 1 or set(review) - allowed:
        raise ValueError("Unsupported review schema")


def _promote_exclusions(
    payload: dict[str, Any], review: dict[str, Any], new: Snapshot
) -> set[tuple[str, int, str]]:
    """Remove exact historical exclusions only if a reviewed acquisition replaces them."""
    exclusions = payload["delegations_and_exclusions"]
    promoted = set()
    for move in review.get("promoted_exclusions", []):
        source = move["from"]
        if (
            set(source) != {"file", "line", "expression"}
            or type(move["count"]) is not int
        ):
            raise ValueError("Invalid promoted exclusion selector")
        matching = [
            row for row in exclusions if all(row.get(k) == v for k, v in source.items())
        ]
        if not matching or len(matching) != move["count"]:
            raise ValueError("Promoted exclusion count differs from reviewed source")
        exclusions[:] = [row for row in exclusions if row not in matching]
        site = _locate(new, move["to"])
        promoted.add((site["file"], site["line"], site["expression"]))
    return promoted


def _apply_exclusion_moves(
    payload: dict[str, Any], review: dict[str, Any], new: Snapshot
) -> None:
    """Move reviewed exclusions or retire them when their source file is deleted."""
    exclusions = payload.get("delegations_and_exclusions", [])
    if not isinstance(exclusions, list):
        raise ValueError("Catalog exclusions must be a list")
    for move in review.get("exclusion_moves", []):
        if set(move) != {"from", "to"}:
            raise ValueError("Invalid exclusion move schema")
        source = move["from"]
        if set(source) - {
            "file",
            "line",
            "expression",
            "call",
            "source_segment",
            "reason",
        }:
            raise ValueError("Invalid exclusion move source selector")
        matches = [
            index
            for index, ref in enumerate(exclusions)
            if all(ref.get(key) == value for key, value in source.items())
        ]
        if len(matches) != 1:
            raise ValueError("Reviewed exclusion move was missing or ambiguous")
        destination = move["to"]
        if destination is None:
            if (
                set(source) != {"file", "line", "expression"}
                or source["file"] in new.sources
            ):
                raise ValueError(
                    "Exclusion retirement requires an exact deleted source"
                )
            del exclusions[matches[0]]
            continue
        target = _locate(new, destination)
        target["scope"] = destination["scope"]
        target["reason"] = destination["reason"]
        exclusions[matches[0]] = target


def _apply_operation_alias_moves(
    payload: dict[str, Any], review: dict[str, Any], new: Snapshot
) -> None:
    """Relocate an unchanged delegated call to an explicitly reviewed scope."""
    records = {row["identity"]: row for row in payload["resources"]}
    updates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for move in review.get("operation_alias_moves", []):
        if set(move) != {"identity", "file", "line", "target"}:
            raise ValueError("Invalid reviewed operation alias move")
        owner = records.get(move["identity"])
        target = move["target"]
        if owner is None or target["file"] != move["file"]:
            raise ValueError("Operation alias move must retain its resource and file")
        located = _locate(new, target)
        linked_refs = [
            _matching_operation_alias(collection, move, located)
            for collection in (payload["operation_aliases"], owner["operation_aliases"])
        ]
        updates.extend((ref, located) for ref in linked_refs)
    for ref, located in updates:
        for key in ("line", "source_commit", "source_blob", "content_sha256"):
            ref[key] = located[key]


def _matching_operation_alias(
    collection: list[dict[str, Any]], move: dict[str, Any], target: dict[str, Any]
) -> dict[str, Any]:
    """Require one unchanged call in each alias index before writing either."""
    matches = [
        ref
        for ref in collection
        if ref["file"] == move["file"]
        and ref["line"] == move["line"]
        and ref["resource_identity"] == move["identity"]
        and ref["expression"] == target.get("expression")
    ]
    if len(matches) != 1:
        raise ValueError("Operation alias move must match one unchanged call")
    return matches[0]


def _apply_reference_moves(
    payload: dict[str, Any], review: dict[str, Any], new: Snapshot
) -> None:
    """Apply exact, reviewed moves for resource references that changed files."""
    records = {row["identity"]: row for row in payload["resources"]}
    allowed_fields = {"creation_sites", "production_binding", "cleanup_sources"}
    for move in review.get("reference_moves", []):
        record, fields, source, target = _validated_reference_move(
            move, records, allowed_fields
        )
        matches = sum(
            _move_matching_references(record.get(field, []), source, target, new)
            for field in fields
        )
        if matches != len(fields):
            raise ValueError("Reviewed reference move was missing or ambiguous")
    _apply_exclusion_moves(payload, review, new)
    _apply_operation_alias_moves(payload, review, new)


def _validated_reference_move(
    move: dict[str, Any],
    records: dict[str, dict[str, Any]],
    allowed_fields: set[str],
) -> tuple[dict[str, Any], list[str], dict[str, Any], dict[str, Any]]:
    if set(move) != {"identity", "fields", "from", "to"}:
        raise ValueError("Invalid reviewed reference move schema")
    fields = move["fields"]
    if move["identity"] not in records or not set(fields) <= allowed_fields:
        raise ValueError("Reference move must name an existing resource and fields")
    source = move["from"]
    if set(source) - {"file", "line", "expression", "source_segment"}:
        raise ValueError("Invalid reviewed reference move source selector")
    return records[move["identity"]], fields, source, move["to"]


def _move_matching_references(
    refs: list[dict[str, Any]],
    source: dict[str, Any],
    target: dict[str, Any],
    new: Snapshot,
) -> int:
    matches = 0
    for index, ref in enumerate(refs):
        if not all(ref.get(key) == value for key, value in source.items()):
            continue
        located = _locate(new, target)
        binding = {
            key: value for key, value in ref.items() if key.startswith("binding_")
        }
        module = (
            target["file"].removeprefix("src/").removesuffix(".py").replace("/", ".")
        )
        expected_caller = module + "." + target["scope"]
        if "binding_caller" in target:
            if target["binding_caller"] != expected_caller:
                raise ValueError(
                    "Reviewed binding_caller must match the relocated module scope"
                )
            binding["binding_caller"] = target["binding_caller"]
        caller = binding.get("binding_caller")
        if caller is not None and caller != expected_caller:
            raise ValueError(
                "A reference move cannot silently change its binding caller"
            )
        refs[index] = {**binding, **located}
        matches += 1
    return matches


def _apply_resource_reviews(
    payload: dict[str, Any], review: dict[str, Any], new: Snapshot
) -> None:
    records = {row["identity"]: row for row in payload["resources"]}
    for identity, update in review.get("resource_updates", {}).items():
        if set(update) - {
            "creator",
            "owner",
            "closer",
            "shutdown_contract",
            "call_path",
            "production_entrypoint",
            "scenarios",
        }:
            raise ValueError(
                "Existing resource identity, acquisition and qualification cannot be replaced"
            )
        records[identity].update(update)
    for identity, selectors in review.get("additional_bindings", {}).items():
        records[identity]["production_binding"].extend(
            _locate(new, s) for s in selectors
        )
    for record in deepcopy(review.get("new_resources", [])):
        record["creation_sites"] = [
            _locate(new, s) for s in record.pop("site_selectors")
        ]
        bindings = record.pop("binding_selectors", [])
        record["production_binding"] = (
            [_locate(new, s) for s in bindings]
            if bindings
            else deepcopy(record["creation_sites"])
        )
        record["cleanup_sources"] = [
            _locate(new, s) for s in record.pop("cleanup_selectors", [])
        ]
        if record["identity"] in records:
            raise ValueError("New resource duplicates an existing identity")
        records[record["identity"]] = record
        payload["resources"].append(record)
    for selector in review.get("new_exclusions", []):
        ref = _locate(new, selector)
        ref["scope"], ref["reason"] = selector["scope"], selector["reason"]
        payload["delegations_and_exclusions"].append(ref)


def _relocate_shutdown_sites(original: dict[str, Any], payload: dict[str, Any]) -> None:
    previous = {record["identity"]: record for record in original["resources"]}
    for record in payload["resources"]:
        prior = previous.get(record["identity"])
        if prior is None or not record.get("shutdown_by_site"):
            continue
        locations: dict[tuple[str, int], set[tuple[str, int]]] = {}
        for old_site, new_site in zip(
            prior["creation_sites"], record["creation_sites"], strict=True
        ):
            old = (old_site["file"], old_site["line"])
            new = (new_site["file"], new_site["line"])
            locations.setdefault(old, set()).add(new)
        for shutdown in record["shutdown_by_site"]:
            old = (shutdown["file"], shutdown["line"])
            candidates = locations.get(old)
            if candidates is None:
                continue
            if len(candidates) != 1:
                raise ValueError(f"Ambiguous shutdown site relocation: {old}")
            shutdown["file"], shutdown["line"] = next(iter(candidates))


def _require_homogeneous_shutdown_contract(
    shutdowns: list[dict[str, Any]], sites: list[dict[str, Any]]
) -> None:
    """Reject mixed contracts or mismatched shutdown/creation censuses."""
    contracts = {(row["file"], row["closer"], row["contract"]) for row in shutdowns}
    if len(contracts) != 1 or len(shutdowns) != len(sites):
        raise ValueError("Coordinate refresh requires one shared shutdown contract")


def _rebind_shutdown_lines(
    shutdowns: list[dict[str, Any]], sites: list[dict[str, Any]]
) -> None:
    """Copy verified creation-site lines onto matching shutdown rows."""
    for shutdown, site in zip(shutdowns, sites, strict=True):
        if shutdown["file"] != site["file"]:
            raise ValueError("Shutdown and creation files differ")
        shutdown["line"] = site["line"]


def _refresh_cleanup_labels(record: dict[str, Any]) -> None:
    """Rebind each original closer component once, even when line ranges overlap."""
    replacements: dict[str, str] = {}
    for source in record["cleanup_sources"]:
        old = source["cleanup_relation"]
        label, _, line = old.rpartition(":")
        if not label.endswith(" at " + source["file"]) or not line.isdecimal():
            continue
        updated = f"{label}:{source['line']}"
        if replacements.setdefault(old, updated) != updated:
            raise ValueError("One cleanup label has multiple verified destinations")
        source["cleanup_relation"] = updated
    for owner in [record, *record["shutdown_by_site"]]:
        closer = owner["closer"]
        if not isinstance(closer, str):
            raise TypeError("Resource closer label must be a string")
        owner["closer"] = "; ".join(
            replacements.get(component, component) for component in closer.split("; ")
        )


def _select_reviewed_shutdown_row(
    record: dict[str, Any], old_line: int, target: dict[str, Any]
) -> dict[str, Any]:
    key = ("file", "line", "expression")
    if not any(
        all(site[k] == target[k] for k in key) for site in record["creation_sites"]
    ):
        raise ValueError("Shutdown move target must be a verified creation site")
    rows = [
        row
        for row in record["shutdown_by_site"]
        if row["file"] == target["file"] and row["line"] == old_line
    ]
    if len(rows) != 1:
        raise ValueError("Shutdown move must match one existing row")
    return rows[0]


def _apply_reviewed_shutdown_moves(
    records: dict[str, dict[str, Any]], review: dict[str, Any], new: Snapshot
) -> None:
    """Resolve every move against the same pre-move coordinates."""
    updates: dict[str, dict[int, tuple[dict[str, Any], int]]] = {}
    for move in review.get("shutdown_site_moves", []):
        if set(move) != {"identity", "old_line", "target"}:
            raise ValueError("Invalid reviewed shutdown move schema")
        identity = move["identity"]
        target = _locate(new, move["target"])
        row = _select_reviewed_shutdown_row(records[identity], move["old_line"], target)
        selected = updates.setdefault(identity, {})
        if id(row) in selected:
            raise ValueError("Shutdown moves must select distinct rows")
        selected[id(row)] = (row, target["line"])
    for identity, selected in updates.items():
        record = records[identity]
        _apply_shutdown_batch(record, selected)
        _refresh_cleanup_labels(record)


def _apply_reviewed_shutdown_contract_updates(
    records: dict[str, dict[str, Any]], review: dict[str, Any], new: Snapshot
) -> None:
    """Update an exact relocated site's lifecycle narrative after explicit review."""
    updates: list[tuple[dict[str, Any], str]] = []
    seen: set[int] = set()
    for update in review.get("shutdown_contract_updates", []):
        if set(update) != {"identity", "target", "expected_contract", "contract"}:
            raise ValueError("Invalid reviewed shutdown contract update schema")
        target = update["target"]
        if set(target) != {"file", "line", "scope", "call", "expression"}:
            raise ValueError(
                "Shutdown contract update requires an exact acquisition selector"
            )
        site = _locate(new, target)
        record = records[update["identity"]]
        row = _select_reviewed_shutdown_row(record, site["line"], site)
        expected, replacement = update["expected_contract"], update["contract"]
        if (
            row["contract"] != expected
            or not isinstance(expected, str)
            or not expected.strip()
            or not isinstance(replacement, str)
            or not replacement.strip()
            or replacement == expected
            or id(row) in seen
        ):
            raise ValueError(
                "Shutdown contract update must identify one unchanged prior contract"
            )
        seen.add(id(row))
        updates.append((row, replacement))
    for row, replacement in updates:
        row["contract"] = replacement


def _apply_shutdown_batch(
    record: dict[str, Any], selected: dict[int, tuple[dict[str, Any], int]]
) -> None:
    """Reject convergent moves before replacing coordinates for this resource."""
    locations = [
        (row["file"], selected.get(id(row), (row, row["line"]))[1])
        for row in record["shutdown_by_site"]
    ]
    if len(locations) != len(set(locations)):
        raise ValueError("Shutdown moves must retain distinct destinations")
    for row, line in selected.values():
        row["line"] = line


def _refresh_shutdown_coordinates(record: dict[str, Any]) -> None:
    """Rebind reviewed homogeneous shutdown rows to their verified creation sites."""
    shutdowns = record["shutdown_by_site"]
    sites = record["creation_sites"]
    _require_homogeneous_shutdown_contract(shutdowns, sites)
    _rebind_shutdown_lines(shutdowns, sites)
    _refresh_cleanup_labels(record)


def _add_reviewed_creation_sites(
    payload: dict[str, Any], review: dict[str, Any], new: Snapshot
) -> None:
    """Extend an existing owner's census without replacing historical sites."""
    records = {row["identity"]: row for row in payload["resources"]}
    for identity, entries in review.get("additional_sites", {}).items():
        record = records[identity]
        if record.get("shutdown_by_site") == {}:
            record["shutdown_by_site"] = []
        if not isinstance(record.get("shutdown_by_site", []), list):
            raise ValueError("Invalid shutdown_by_site for additional sites")
        for entry in entries:
            if set(entry) != {"site", "shutdown"} or not entry["shutdown"].strip():
                raise ValueError(
                    "Additional sites require an exact reviewed shutdown contract"
                )
            site = _locate(new, entry["site"])
            record["creation_sites"].append(site)
            record.setdefault("shutdown_by_site", []).append(
                {
                    "file": site["file"],
                    "line": site["line"],
                    "closer": record["closer"],
                    "contract": entry["shutdown"],
                }
            )


def build_requalification(root: Path, review: dict[str, Any]) -> dict[str, Any]:
    """Construct a candidate only after proving the old and new source closures."""
    _validate_review_schema(review)
    original = _catalog(root, review["catalog_ref"])
    old = _snapshot(root, original["source_commit"])
    new = _snapshot(root, review["source_ref"])
    errors = inventory.validate_inventory(original, old.sources, old.blobs)
    if errors:
        raise ValueError("Invalid original catalog: " + "; ".join(errors))
    changed = {
        p
        for p in old.sources.keys() | new.sources.keys()
        if old.sources.get(p) != new.sources.get(p)
    }
    decisions = review["source_reviews"]
    if set(decisions) != changed or any(
        not isinstance(v, str) or not v.strip() for v in decisions.values()
    ):
        raise ValueError(
            "Every changed source requires an explicit review; no extra or missing decisions"
        )
    payload = deepcopy(original)
    promoted = _promote_exclusions(payload, review, new)
    _apply_reference_moves(payload, review, new)
    for ref in inventory._references(payload):
        if ref["file"] in changed and ref.get("source_commit") != new.commit:
            _relocate(
                ref,
                old,
                new,
                review.get("expression_updates", {}).get(ref["file"], {}),
                review.get("segment_updates", {}).get(ref["file"], {}),
                review.get("line_updates", {})
                .get(ref["file"], {})
                .get(str(ref["line"])),
            )
    _apply_resource_reviews(payload, review, new)
    _relocate_shutdown_sites(original, payload)
    records = {row["identity"]: row for row in payload["resources"]}
    _apply_reviewed_shutdown_moves(records, review, new)
    _apply_reviewed_shutdown_contract_updates(records, review, new)
    for identity in review.get("refresh_shutdown_coordinates", []):
        _refresh_shutdown_coordinates(records[identity])
    _add_reviewed_creation_sites(payload, review, new)
    for ref in inventory._references(payload):
        path = ref["file"]
        ref.update(
            source_commit=new.commit,
            source_blob=new.blobs[path].oid,
            content_sha256=new.blobs[path].sha256,
        )
    payload.update(
        source_commit=new.commit,
        source_tree=new.tree,
        source_files={p: b.oid for p, b in new.blobs.items()},
    )
    payload["source_requalification"] = {
        "catalog_ref": review["catalog_ref"],
        "source_ref": new.commit,
        "baseline_source_ref": original.get("source_requalification", {}).get(
            "baseline_source_ref", old.commit
        ),
        "review_sha256": hashlib.sha256(
            json.dumps(review, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "production_file_count": len(new.sources),
        "definition_count": len(payload["resources"]),
        "creation_site_count": sum(
            len(row["creation_sites"]) for row in payload["resources"]
        ),
        "runtime_result": "NOT_RUN_12553",
    }
    payload["accepted_site_keys"] = sorted(
        [s["file"], s["line"], s["expression"]]
        for row in payload["resources"]
        for s in row["creation_sites"]
    )
    if not promoted.issubset(map(tuple, payload["accepted_site_keys"])):
        raise ValueError("Promoted exclusions require a recorded acquisition site")
    if (
        payload["prior_candidate_dispositions"]
        != original["prior_candidate_dispositions"]
    ):
        raise ValueError("Historical dispositions must remain unchanged")
    tracked = _git(root, "ls-files", "-z", "--", "src/bioetl").decode().split("\0")
    working = {p: (root / p).read_bytes() for p in tracked if p.endswith(".py")}
    errors = inventory.validate_inventory(payload, working, new.blobs)
    if errors:
        raise ValueError("Unqualified target source: " + "; ".join(errors))
    return payload


def main(argv: list[str] | None = None) -> int:
    """Check/update only the active inventory through its original canonical writer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--update", action="store_true")
    args = parser.parse_args(argv)
    root = inventory.ROOT
    try:
        path = (root / args.review).resolve(strict=True)
        if not path.is_relative_to((root / "configs/quality").resolve()):
            raise ValueError("Review must be a repository quality input")
        expected = build_requalification(
            root, json.loads(path.read_text(encoding="utf-8"))
        )
        projection = inventory.render(expected)
        if args.update:
            inventory.write_catalog(expected, root=root)
            (root / inventory.REPORT).write_text(
                projection, encoding="utf-8", newline="\n"
            )
        actual = inventory.load_catalog(root)
        actual.pop("resource_parts", None)
        if (
            actual != expected
            or (root / inventory.REPORT).read_text(encoding="utf-8") != projection
        ):
            print("Reviewed source requalification is stale; run --update")
            return 1
        print(
            "PASS: reviewed source delta; runtime qualification remains NOT_RUN_12553"
        )
        return 0
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f"Source requalification refused: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
