# STEREO-06 fixed public benchmark corpus

This fixture is permitted public chemical structure data, not patient data and
not an anonymized or representative clinical/drug population. Public source
identifiers are retained for per-record attribution and audit. The unidentified
previous draft is preserved locally under
`reports/stereochemistry-13955/original-draft/`, not accepted as evidence.

## Source and license

- ChEMBL team / EMBL-EBI: 980 selected canonical SMILES; database content
  [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
  [Official policy](https://chembl.gitbook.io/chembl-interface-documentation/frequently-asked-questions/general-questions).
  This ChEMBL-derived selection and transformed serialization retain the
  attribution/share-alike license; the project code license does not replace it.
- PubChem / NCBI / U.S. National Library of Medicine: 20 computed compound SMILES
  retrieved through PUG REST, not depositor annotations or proprietary CAS data.
  [About PubChem](https://pubchem.ncbi.nlm.nih.gov/docs/about).
- Changes: structure-only extraction, source IDs, deterministic ordering and
  literal deduplication. No bioactivities, people or annotations are redistributed.

The JSON records acquisition URLs, UTC time, raw response SHA-256 values and
per-record source IDs. Raw responses remain locally under
`reports/stereochemistry-13955/source-snapshots/`. Their hashes are acquisition
evidence, not a claim that mutable live APIs are immutable archives. ChEMBL
status returned HTTP 500; no unverified release number is asserted. The vendored
JSON and checked-in record digest freeze the sample.

## Frozen selection and complexity

Select PubChem CIDs 1-20, then the first 980 nonempty distinct ChEMBL canonical
SMILES from page 0 ordered lexicographically by molecule_chembl_id; exclude
cross-provider literal duplicates. Do not filter by calculation success or speed.
The convenience-sample distribution is not provider prevalence.

Ordered record SHA-256 (JSON sorted keys, separators comma/colon, UTF-8):
`9fb0ef91171f13a7d0f5b5d2b6dbd9301c1baf9831ac22a04840a6cfbbe0e433`.

Structural descriptors measured with RDKit 2026.09.3 before performance runs:

| Descriptor | Distribution |
| --- | --- |
| Heavy atoms | <=15: 69; 16-30: 558; 31-50: 348; 51+: 25 |
| RDKit rings | 0: 33; 1: 79; 2-3: 496; 4+: 392 |
| Potential stereo elements | 0: 395; 1: 263; 2-3: 227; 4+: 115 |
| Connected polycyclic graphs | 860/1000 (86%); E-V+1 >=2, the adapter predicate |
| Disconnected inputs | 34/1000; benchmarked without silent cleanup |

`potential_stereo_centers` is the retained JSON field name; it counts all
RDKit FindPotentialStereo elements, including double bonds, not just atoms.

## Measured refusal composition

The release candidate computes 908 of 1000 records (90.8%): 474 computed and
434 achiral. The remaining 91 records are documented adapter refusals on the
pinned sample, not corrupt data.

| Refusal reason | Records | Meaning |
| --- | --- | --- |
| multicomponent_input | 34 | disconnected input, benchmarked without silent cleanup |
| enumeration_inconclusive | 25 | the complete stereo set cannot be enumerated conclusively |
| legacy_dependent_stereo | 24 | the result depends on legacy stereo perception |
| embedding_inconclusive | 5 | the 3D embedding of a stereoisomer failed |
| unsupported_stereochemistry | 3 | the structure uses stereochemistry the adapter does not support |

One further record reaches the limit_exceeded budget. Selection never filters
by calculation success, so the corpus keeps these records. The acceptance gate
therefore allows documented refusals inside a bounded share and requires a
dominant share of successful computations.

## Independent chemical reference basis

The property-test reference tuples were fixed before execution, not generated
from the current enumerator or list ordering. Basis: small-graph stereochemistry.

- Tartaric acid: RR/SS mirror pair plus achiral RS=SR meso: (1,2,1).
  Fixing one center leaves one chiral member and one meso member: (0,1,1).
- One unassigned tetrahedral center (2-butanol, alanine): (1,2,0).
  Fixing it leaves a single member, not a complete mirror pair: (0,1,0).
- Two inequivalent unassigned centers (2,3-pentanediol): four configurations,
  two pairs and no internal symmetry: (2,4,0).
- Camphor: rigid bicyclic geometry restricts relative bridgehead configuration;
  its two enantiomers form (1,2,0). The assigned control is (0,1,0).
- One tetrahedral center plus an E/Z bond: (2,4,0). But-2-ene has two achiral
  E/Z configurations: (0,0,2); fixed E gives (0,0,1).
- Selected symmetric meso control: its mirror is the same structure, (0,0,1).
  Benzene and ethanol each have one achiral outcome, (0,0,1).

Tuples: (enantiomer_pairs, chiral_isomers, achiral_isomers). Exact SMILES are in
`tests/unit/infrastructure/adapters/test_stereochemistry_properties.py`.
Hypothesis generates unassigned acyclic reflection-closed graphs. Assigned
negative controls explicitly disprove a universal parity assertion.
