"""PARENT-01 provenance, integrity, explicit forms and preservation examples."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from urllib.parse import urlparse

import pytest

from bioetl.domain.normalization.parent_fragments import (
    FragmentCategory,
    ParentFragmentCatalog,
    RemovalPolicy,
)
from bioetl.infrastructure.config.parent_fragment_loader import (
    _bundle_path,
    load_parent_fragment_catalog,
)

pytestmark = pytest.mark.unit

BUNDLE = (
    Path(__file__).resolve().parents[4] / "configs/reference/parent_fragments/1.0.0"
)
DIGEST = "b6dd5d46084bdc263f93cd372ce14615514f779103cf9651a960da18bcfededd"
COMMIT = "d252cd22d67674da4fa607b761c5b5a144cfdf07"


@pytest.fixture(scope="module")
def catalog() -> ParentFragmentCatalog:
    return load_parent_fragment_catalog(BUNDLE, expected_sha256=DIGEST)


def _has_host(url: str, host: str) -> bool:
    """Check that URL hostname equals host or is a subdomain of host.

    Uses urlparse to avoid substring bypass (CWE-020):
    "dailymed.nlm.nih.gov" in url would match https://evil.com/dailymed.nlm.nih.gov
    or https://evil-dailymed.nlm.nih.gov.evil.com.
    """

    hostname = (urlparse(url).hostname or "").lower()
    host = host.lower()
    return hostname == host or hostname.endswith("." + host)


def _repin(bundle: Path, filename: str) -> str:
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["files"][filename] = hashlib.sha256(
        (bundle / filename).read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return hashlib.sha256(manifest_path.read_bytes()).hexdigest()


def test_bundle_hash_and_deterministic_load(catalog: ParentFragmentCatalog) -> None:
    assert catalog == load_parent_fragment_catalog(BUNDLE, expected_sha256=DIGEST)
    assert (BUNDLE / "manifest.sha256").read_text().split()[0] == DIGEST
    assert catalog.version == "1.0.0"
    assert catalog.sha256 == DIGEST
    assert len(catalog.entries) == 171
    assert {e.category for e in catalog.entries} == set(FragmentCategory)


def test_every_upstream_row_is_accounted_for(catalog: ParentFragmentCatalog) -> None:
    for filename in ("salts.smi", "solvents.smi"):
        rows = (BUNDLE / "upstream" / filename).read_text().splitlines()
        for line, row in enumerate(rows, 1):
            if not row.strip():
                continue
            name, smiles = row.split("	")
            result = catalog.classify(smiles)
            assert result.entry is not None, (filename, name)
            assert any(
                ref.url.endswith("/" + filename)
                and ref.revision == COMMIT
                and ref.locator == f"{line}: {name}"
                for ref in result.entry.provenance
            )


def test_all_entries_have_auditable_removal_basis(
    catalog: ParentFragmentCatalog,
) -> None:
    for entry in catalog.entries:
        assert entry.version == catalog.version
        assert entry.removal_conditions and entry.rationale and entry.role
        assert entry.provenance and entry.forms
        assert all(ref.url and ref.revision and ref.locator for ref in entry.provenance)
        for form in entry.forms:
            result = catalog.classify(form.smiles)
            assert result.entry == entry
            assert result.input_smiles == form.smiles
            assert result.action == "retain"
            assert form.basis and type(form.formal_charge) is int


@pytest.mark.parametrize(
    ("smiles", "entry_id", "charge"),
    [
        ("O", "water", 0),
        ("[OH2]", "water", 0),
        ("Cl", "chloride", 0),
        ("[Cl-]", "chloride", -1),
        ("[Na]", "sodium", 0),
        ("[Na+]", "sodium", 1),
        ("[K+]", "potassium", 1),
        ("[Mg+2]", "magnesium", 2),
        ("OS(=O)(=O)O", "sulfate", 0),
        ("[O-]S(=O)(=O)[O-]", "sulfate", -2),
        ("CCO", "ethanol", 0),
    ],
)
def test_explicit_forms(
    catalog: ParentFragmentCatalog, smiles: str, entry_id: str, charge: int
) -> None:
    entry = catalog.classify(smiles).entry
    assert entry is not None and entry.entry_id == entry_id
    assert next(f for f in entry.forms if f.smiles == smiles).formal_charge == charge


@pytest.mark.parametrize(
    "smiles",
    [
        "F[B-](F)(F)F",
        "F[P](F)(F)(F)(F)F",
        "F[P-](F)(F)(F)(F)F",
        "OCl(=O)(=O)=O",
        "[O-]Cl(=O)(=O)=O",
        "[O-][Cl+3]([O-])([O-])[O-]",
        "Oc1c(cc(cc1[N+](=O)[O-])[N+](=O)[O-])[N+](=O)[O-]",
        "[O-]c1c(cc(cc1[N+](=O)[O-])[N+](=O)[O-])[N+](=O)[O-]",
        "[Ba]",
        "[Ba+2]",
        "[Bi]",
        "[Bi+3]",
    ],
)
def test_protected_fragments_are_retained(
    catalog: ParentFragmentCatalog, smiles: str
) -> None:
    result = catalog.classify(smiles)
    assert result.entry is not None
    assert result.entry.category == FragmentCategory.RETAINED_COUNTERIONS
    assert result.entry.removal_policy == RemovalPolicy.RETAIN
    assert result.entry.rationale
    assert result.warnings == ("RETAIN_OUTSIDE_DEFAULT_PERMITTED_SET",)
    assert result.input_smiles == smiles and result.action == "retain"


@pytest.mark.parametrize(
    "smiles",
    ["OC(=O)C(F)(F)F", "O=C(O)C(F)(F)F", "O=C([O-])C(F)(F)F", "[O-]C(=O)C(F)(F)F"],
)
def test_tfa_requires_signed_decision(
    catalog: ParentFragmentCatalog, smiles: str
) -> None:
    result = catalog.classify(smiles)
    assert result.entry is not None
    assert result.entry.entry_id == "triflutate"
    assert result.entry.removal_policy == RemovalPolicy.RETAIN
    assert result.warnings == ("TFA_RETAIN_PENDING_SIGNED_DECISION",)
    assert "signed" in result.entry.rationale
    assert result.action == "retain"


@pytest.mark.parametrize(
    "smiles",
    [
        "CCCO",
        " CCO",
        "CCO ",
        "OCC",
        "[2H]O[2H]",
        "[OH-]",
        "[OH3+]",
        "CCO.O",
        "CC[NH3+].[Cl-]",
        "[Ba+2].[O-]S(=O)(=O)[O-]",
        "O=[Bi]O",
        "[Bi+3]OC",
        "C[Bi](C)C",
        "[Ba+2]->O",
        "",
    ],
)
def test_no_similarity_expansion_or_blanket_metal_rule(
    catalog: ParentFragmentCatalog, smiles: str
) -> None:
    result = catalog.classify(smiles)
    assert result.entry is None
    assert result.input_smiles == smiles
    assert result.action == "retain"
    assert result.warnings == ("UNKNOWN_FRAGMENT_RETAINED",)


def test_usage_evidence_is_not_removal_authority(
    catalog: ParentFragmentCatalog,
) -> None:
    for entry in catalog.entries:
        if entry.category == FragmentCategory.PHARMACEUTICAL_SALTS:
            assert any(
                _has_host(ref.url, "dailymed.nlm.nih.gov") for ref in entry.provenance
            )
            assert entry.removal_policy == RemovalPolicy.REQUIRES_ROLE_PROOF
        if entry.category == FragmentCategory.SOLVENTS:
            assert any(_has_host(ref.url, "ich.org") for ref in entry.provenance)
        if entry.category in (
            FragmentCategory.SOLVENTS,
            FragmentCategory.PHARMACEUTICAL_SALTS,
        ):
            assert all(
                catalog.classify(f.smiles).action == "retain" for f in entry.forms
            )


@pytest.mark.parametrize(
    "filename",
    [
        "manifest.json",
        "water.json",
        "upstream/LICENSE",
        "upstream/salts.smi",
        "upstream/solvents.smi",
    ],
)
def test_tampered_bytes_rejected(tmp_path: Path, filename: str) -> None:
    shutil.copytree(BUNDLE, tmp_path, dirs_exist_ok=True)
    target = tmp_path / filename
    target.write_bytes(target.read_bytes() + b" ")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_parent_fragment_catalog(tmp_path, expected_sha256=DIGEST)


@pytest.mark.parametrize(
    "mutation",
    ["category", "version", "form", "provenance", "unknown_field", "charge", "role"],
)
def test_invalid_dictionary_rejected_even_after_repin(
    tmp_path: Path, mutation: str
) -> None:
    shutil.copytree(BUNDLE, tmp_path, dirs_exist_ok=True)
    filename = "solvents.json"
    path = tmp_path / filename
    payload = json.loads(path.read_bytes())
    entry = payload["entries"][0]
    if mutation == "category":
        entry["category"] = "water"
    elif mutation == "version":
        entry["version"] = "2.0.0"
    elif mutation == "form":
        entry["forms"][0]["smiles"] = "O"
    elif mutation == "provenance":
        entry["provenance"] = []
    elif mutation == "charge":
        entry["forms"][0]["formal_charge"] = True
    elif mutation == "role":
        entry["role"] = "automatic_removal"
    else:
        entry["automatic_remove"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    digest = _repin(tmp_path, filename)
    with pytest.raises(ValueError):
        load_parent_fragment_catalog(tmp_path, expected_sha256=digest)


@pytest.mark.parametrize(
    "filename", ["../outside.json", "C:/outside.json", "unknown.json"]
)
def test_unexpected_manifest_files_rejected(tmp_path: Path, filename: str) -> None:
    shutil.copytree(BUNDLE, tmp_path, dirs_exist_ok=True)
    path = tmp_path / "manifest.json"
    payload = json.loads(path.read_bytes())
    payload["files"][filename] = "0" * 64
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected or missing"):
        load_parent_fragment_catalog(
            tmp_path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        )


def test_manifest_version_must_match_dictionaries(tmp_path: Path) -> None:
    shutil.copytree(BUNDLE, tmp_path, dirs_exist_ok=True)
    path = tmp_path / "manifest.json"
    payload = json.loads(path.read_bytes())
    payload["version"] = "2.0.0"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="Manifest category/version mismatch"):
        load_parent_fragment_catalog(
            tmp_path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        )


def test_bundle_rejects_traversal_and_resolved_paths_outside_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "bundle"
    with pytest.raises(ValueError, match="Unsafe parent-fragment"):
        _bundle_path(root, "../other.json")
    # Model a link leaving the bundle without requiring symlink privileges.
    resolve = Path.resolve

    def resolve_link(path: Path) -> Path:
        return tmp_path / "other.json" if path == root / "entry.json" else resolve(path)

    monkeypatch.setattr(Path, "resolve", resolve_link)
    with pytest.raises(ValueError, match="escapes its directory"):
        _bundle_path(root, "entry.json")
