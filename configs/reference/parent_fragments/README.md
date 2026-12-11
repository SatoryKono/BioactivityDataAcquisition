# Parent-fragment reference dictionaries (PARENT-01)

Version 1.0.0 is a classification-only reference bundle, not a parent extractor.
No pipeline is enabled or modified by loading these dictionaries. Every result,
including unknown forms, retains the exact input. There is no removal API.

## Categories and evidence

| Dictionary | Entries | Meaning |
| --- | ---: | --- |
| [water](1.0.0/water.json) | 1 | Explicit O and [OH2] forms, with both upstream references |
| [solvents](1.0.0/solvents.json) | 8 | Remaining upstream solvent candidates, not proven solvates |
| [pharmaceutical_salts](1.0.0/pharmaceutical_salts.json) | 5 | Chloride, sodium, potassium, magnesium and sulfate candidates |
| [retained_counterions](1.0.0/retained_counterions.json) | 7 | BF4, PF6, perchlorate, picrate, standalone Ba/Bi forms, TFA |
| [unreviewed_salts](1.0.0/unreviewed_salts.json) | 150 | Other upstream salt seeds; no removal authorization |

These are disjoint categories, not priority-ordered overlapping lists. All 163
salt rows and 9 solvent rows are accounted for; the duplicate water identity is
merged into one entry with two source locators. No unreviewed upstream seed is
silently promoted to a pharmaceutical counterion. The pharmaceutical subset is
intentionally non-exhaustive.

The [SUTAB label](https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=dddd2701-4d46-44de-a9f8-303d4dcceef7),
SPL version 7, lists sodium sulfate, magnesium sulfate and potassium chloride as
active substances. This supports pharmaceutical usage of the five selected
ionic constituents, not removal from any particular record. Indeed, these salts
can themselves be active ingredients. The legacy neutral templates remain
explicit upstream representations, not claims that neutral metal atoms are
pharmaceutical salt forms.

[ICH Q3C(R9)](https://ich.org/guidelines/q3c/) addresses residual solvents and
pharmaceutical exposure limits. It does not authorize deleting a disconnected
structure merely because it matches a solvent. Its citation documents scope,
not evidence that a given record contains a solvate. Orange Book listings or
Handbook usage evidence likewise establish particular form usage, not universal
spectator roles or global removal permission; neither is claimed as a consulted
per-entry source in this version.

## Provenance and licensing

The byte-preserved [salts.smi](1.0.0/upstream/salts.smi),
[solvents.smi](1.0.0/upstream/solvents.smi), and [LICENSE](1.0.0/upstream/LICENSE)
come from ChEMBL Structure Pipeline, commit
`d252cd22d67674da4fa607b761c5b5a144cfdf07` (version 1.2.4).
Upstream is MIT licensed, copyright 2019 Greg Landrum. The full copyright,
permission notice and disclaimer are preserved. This bundle is a BioETL
derivative classification, not an endorsement by ChEMBL or its authors.

Every entry records a stable ID, version, category, candidate role, explicit
forms with formal charges and a form basis, source URL/revision/row locator,
removal policy, conditions, rationale and warnings. BioETL-added representations
cite the PARENT-01 policy separately from upstream evidence. Upstream names,
including Triflutate and unusual legacy representations, are preserved for
traceability; they are not silently corrected or chemically sanitized.

## Exact matching and preservation

The domain catalog recognizes only complete literal SMILES explicitly listed in
`forms`. Permitted neutral/ionic forms map to a shared entry ID without
rewriting, protonating or neutralizing the input. This is whitelist identity
normalization, not general chemical canonicalization. Alternative serializations,
isotopes, tautomers, similar compounds, substructures and whole dot-separated
mixtures do not acquire a match implicitly. Unknown forms are retained with
`UNKNOWN_FRAGMENT_RETAINED`. Whitespace is not stripped.

For example, O and [OH2] share water identity; [OH-] does not. Cl and [Cl-]
share a legacy chloride candidate identity but retain distinct formal charges.
Ethanol CCO matches; OCC and propanol CCCO do not match this version.

BF4-, PF6-, ClO4-, picrate and the listed standalone [Ba], [Ba+2], [Bi], [Bi+3]
forms are outside the default permitted set and carry an explicit retain reason
and warning. This is not a universal scientific assertion that no pharmaceutical
use exists. There is no element-based rejection or stripping rule: Ba/Bi drugs,
covalent organometallic structures and coordination complexes remain untouched.

TFA neutral and anionic whitelisted forms are always retained with
`TFA_RETAIN_PENDING_SIGNED_DECISION`. No signed decision is claimed here.
Changing that status requires a new version recording the decision URI,
identified scientific approver/signature, date, exact approved forms, scope,
conditions and supporting evidence; a bare match or undocumented toggle is
insufficient.

`requires_role_proof` is metadata describing prerequisites for a future,
separately approved extraction policy, not an executable authorization. A future
consumer must prove the disconnected spectator role per record and preserve
active ingredients, covalently attached groups and coordination components.
Solvent classification, pharmaceutical usage, or undesirable-ion membership
alone must never change composition. This module deliberately cannot remove
anything, even when role proof is supplied externally.

## Integrity, loading and versioning

The [manifest](1.0.0/manifest.json) hashes every dictionary and all three upstream
files with SHA-256. Its independently pinned digest is:

`b6dd5d46084bdc263f93cd372ce14615514f779103cf9651a960da18bcfededd`

The [checksum sidecar](1.0.0/manifest.sha256) is a convenience, not a trust root.
Call `load_parent_fragment_catalog(directory, expected_sha256=...)` from
`bioetl.infrastructure.config.parent_fragment_loader` with an explicit bundle
path and a digest pinned independently of that directory. It returns the pure,
immutable `ParentFragmentCatalog`. Loading rejects digest changes, missing or
unexpected manifest files, escaping symlinks, unknown schema fields, mismatched
versions/categories and duplicate IDs/forms, including cross-category conflicts.
No environment lookup, network, toolkit or global singleton is required.

Published version directories are immutable. Any form, classification, policy,
provenance or upstream-byte change requires a new version directory and manifest,
updated independent pins, rationale and regression tests. Never silently expand
a whitelist using a toolkit equivalence/substructure query.

## Acceptance evidence

The unit tests in `tests/unit/domain/normalization/test_parent_fragments.py`
and `tests/unit/infrastructure/config/test_parent_fragment_loader.py` cover
whole-form matching, aliases and charges, unknown/similar forms, category and
identity conflicts, byte tampering (including license), pinned digest,
per-row upstream coverage, pharmaceutical-use limitations, all protected
examples, TFA warnings, mixtures and Ba/Bi preservation. They do not require
RDKit and do not claim toolkit canonicalization or parent-extraction validation.
