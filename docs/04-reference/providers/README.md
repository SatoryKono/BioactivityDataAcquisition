______________________________________________________________________

Version: 1.1.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team

Last verified: '2026-09-25'

______________________________________________________________________

# Data Providers Documentation

This directory contains documentation for each data source provider integrated with BioETL.

## Supported Providers

| Provider                                          | Entities                                                                | Status |
| ------------------------------------------------- | ----------------------------------------------------------------------- | ------ |
| [ChEMBL](chembl/activity.md)                      | Activity, Assay, Molecule, Target, Publication, plus auxiliary entities | Active |
| [PubChem](pubchem/compound.md)                    | Compound                                                                | Active |
| [UniProt](uniprot/protein.md)                     | Protein, ID Mapping                                                     | Active |
| [PubMed](pubmed/publication.md)                   | Publication                                                             | Active |
| [CrossRef](crossref/publication.md)               | Publication                                                             | Active |
| [OpenAlex](openalex/publication.md)               | Publication                                                             | Active |
| [SemanticScholar](semanticscholar/publication.md) | Publication                                                             | Active |

## ChEMBL Entities

ChEMBL provides comprehensive bioactivity data with multiple entity types:

| Entity                                                     | Document                        | Pipeline Status |
| ---------------------------------------------------------- | ------------------------------- | --------------- |
| [Activity](chembl/activity.md)                             | Entity schema and fields        | Active          |
| [Assay](chembl/assay.md)                                   | Bioassay definitions            | Active          |
| [Molecule](chembl/molecule.md)                             | Chemical compounds              | Active          |
| [Target](chembl/target.md)                                 | Biological targets              | Active          |
| [Assay Parameters](chembl/assay-parameters.md)             | Assay parameter definitions     | Active          |
| [Cell Line](chembl/cell-line.md)                           | Cell line data                  | Active          |
| [Compound Record](chembl/compound-record.md)               | Compound records                | Active          |
| [Publication](chembl/publication.md)                       | Literature references           | Active          |
| [Publication Similarity](chembl/publication-similarity.md) | Publication similarity          | Active          |
| [Publication Term](chembl/publication-term.md)             | Publication terms               | Active          |
| [Protein Class](chembl/protein-class.md)                   | Protein classification          | Active          |
| [Subcellular Fraction](chembl/subcellular-fraction.md)     | Subcellular fraction vocabulary | Active          |
| [Target Component](chembl/target-component.md)             | Target components               | Active          |
| [Target Protein Classification](chembl/target-protein-classification.md) | Target-to-protein-class relation rows | Active |
| [Tissue](chembl/tissue.md)                                 | Tissue and anatomical context   | Active          |

## Provider Configuration

Provider-level configurations are in `configs/providers/{provider}.yaml`,
while pipeline/entity configurations are in `configs/entities/{provider}/`:

```
configs/providers/
- chembl.yaml        # Provider-level source/rate-limit/auth settings
- pubchem.yaml       # Provider-level source/rate-limit/auth settings
- ...

configs/entities/
- chembl/           # ChEMBL pipeline configs
- pubchem/          # PubChem configs
- uniprot/          # UniProt configs
- pubmed/           # PubMed configs
- crossref/         # CrossRef configs
- openalex/         # OpenAlex configs
- semanticscholar/  # SemanticScholar configs
```

## Transport defaults (read 2026-12-16; SSOT stays in `configs/providers/*.yaml`)

Domain retry policy (`src/bioetl/domain/resilience.py`): `max_attempts=3`,
backoff `2.0x`, base `1.0s`, max `60s`, MD5 jitter, retryable
`{429, 500, 502, 503, 504}`. Per-provider `client.max_retries` overrides the
attempt count; `with_api_key` tiers apply when the key env var is set.

| Provider | auth | timeout | max_retries | circuit breaker | rate limit (base / with key) |
| --- | --- | --- | ---: | --- | --- |
| ChEMBL | public | 120s | 8 | 3 / 3000s | 0.1 rps, burst 1 |
| PubChem | public | 30s | 3 | 5 / 300s | 5.0 rps, burst 10 |
| UniProt | public (+key) | 30s | 3 | 5 / 300s | 10.0/20 → 100/200 rps |
| PubMed | api_key | 60s | 3 | 5 / 300s | 3.0/5 → 10/20 rps |
| CrossRef | email | 30s | 3 | 5 / 300s | 50 rps, burst 100 |
| OpenAlex | api_key | 30s | 3 | 5 / 300s | 10 rps, burst 20 |
| SemanticScholar | api_key | 60s | 2 | 10 / 600s | 0.01/1 → 1.0/5 rps |

IUPHAR has no transport row: its adapter (`src/bioetl/infrastructure/adapters/iuphar/`)
is offline by design (local snapshot classification, no HTTP, no VCR family).

## Related Documentation

- [RULES.md](../../00-project/RULES.md) Appendix A - Provider rate limits and libraries
- [03-guides/add-new-source.md](../../03-guides/add-new-source.md) - Adding new providers
- [02-architecture/03-infrastructure-layer.md](../../02-architecture/03-infrastructure-layer.md) - Adapter architecture
- [../normalization/chembl-normalization-overview.md](../normalization/chembl-normalization-overview.md) - Shared ChEMBL normalization governance entrypoint
- [../normalization/non-chembl-normalization-overview.md](../normalization/non-chembl-normalization-overview.md) - Shared non-ChEMBL normalization governance entrypoint
- [../normalization/publication-normalization.md](../normalization/publication-normalization.md) - Raw provider publication types vs derived harmonized taxonomy
- [../normalization/reference-identifiers.md](../normalization/reference-identifiers.md) - Shared identifier-family normalization policy
