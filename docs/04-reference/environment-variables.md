______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Last verified: '2026-12-09'

______________________________________________________________________
# Environment Variables Reference

This document is a **partial** published reference for commonly used
`BIOETL_*` environment variables. It is not an exhaustive dump of every
runtime key. For the onboarding table and additional pipeline/DQ/quarantine
variables, see [README.md](../../README.md#installation) and `.env.example`.

## Core Configuration

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_ENV` | Environment mode (`dev`, `staging`, `prod`). `test` is not a valid mode. | `dev` | No |
| `BIOETL_DATA_DIR` | Directory for data storage | `data` | No |
| `BIOETL_JSON_ENCODER` | JSON encoder implementation (orjson or stdlib) | `""` | No |
| `BIOETL_SILVER_DEDUP_TIMEOUT_SECONDS` | Timeout budget in seconds for Silver deduplication executor work | `60.0` | No |
| `BIOETL_STRICT_MEDALLION` | When True, schema drift in Silver layer raises SchemaEvolutionError | `False` | No |
| `BIOETL_DEBUG` | Enable debug features | `False` | No |
| `BIOETL_TEST_MODE` | Shortens HTTP retry delays, caps request timeout, ignores YAML input filters, and relaxes some local durability paths. It does not replace provider calls with fixtures and is not an offline mode | `False` | No |
| `BIOETL_STRICT_ERROR_HANDLING` | When True, API client errors raise exceptions instead of being silently ignored | `False` | No |
| `BIOETL_ARCHIVE_ROOT` | Optional separate local archive root | unset | No |
| `BIOETL_CONFIGS_ROOT` | Optional override path to the `configs/` tree (read by `configs_root_env.read_bioetl_configs_root_env`) | repository `configs/` | No |
| `BIOETL_ENV_FILE` | Explicit path to an environment file for run-report source identity and diff tooling | `.env` | No |
| `BIOETL_SKIP_ENV_LOCAL` | When set to `1`, skips loading `.env.local` in run-report diff support | `0` | No |
| `BIOETL_PIPELINE` | Root dictionary for pipeline settings | - | No |

The default log level is `INFO`. Use `bioetl run --debug` or workflow `--log-level`. Settings does not read a log-level environment variable.

## Stereochemistry policy

The optional `chemistry` extra installs RDKit. Use `uv sync --locked --extra
chemistry`. The lockfile pins RDKit to 2026.9.3. For CPython 3.12 and 3.13
it includes wheels for Windows x86-64, macOS 11 or later on Apple Silicon,
and glibc 2.28 or later on Linux x86-64 and ARM64.

Precedence applies to each field independently. Explicit `bioetl run` flags
override process environment variables, followed by the repository-root
`.env`, the entity YAML block `pipeline.stereochemistry`, and typed defaults.

| YAML field | Environment variable | CLI flag | Default |
|-----------|----------------------|----------|---------|
| `enabled` | `BIOETL_PIPELINE__STEREOCHEMISTRY__ENABLED` | `--stereo-enabled` / `--no-stereo-enabled` | `false` |
| `max_isomers_limit` | `BIOETL_PIPELINE__STEREOCHEMISTRY__MAX_ISOMERS_LIMIT` | `--max-isomers-limit` | `1024` |
| `try_embedding_mode` | `BIOETL_PIPELINE__STEREOCHEMISTRY__TRY_EMBEDDING_MODE` | `--try-embedding-mode` | `polycyclic` |
| `random_seed` | `BIOETL_PIPELINE__STEREOCHEMISTRY__RANDOM_SEED` | `--stereo-random-seed` | `42` |

The mode accepts `never`, `polycyclic` or `always`. The limit must be
positive. The seed must be between 0 and 2147483647 inclusive. A disabled
policy does not load RDKit or add stereochemistry to the manifest runtime
snapshot. An enabled policy requires the extra and records the effective
settings, policy version `1.0.0` and the version reported by RDKit in the
manifest and effective configuration. This records execution configuration.
Enumeration in the ChEMBL and PubChem transformers is tracked in #13953.

Keep the policy version, toolkit version and effective settings fixed when
reproducing results. A fixed seed establishes neither compatibility across
RDKit releases nor byte-identical output across platform builds. Treat a
change in RDKit version as a change in execution identity.

### RDKit adapter controls

The adapter recognizes tetrahedral atom stereochemistry and double-bond
stereochemistry. The enumeration keeps specified centers and expands supported
unassigned centers. The RDKit estimate is an upper bound for the configured
limit. The adapter counts only after it receives a complete set, deduplicates
canonical isomeric SMILES, and checks whether each mirror is a member of that
set. Reflection inverts tetrahedral tags and preserves double-bond geometry.
The C++ enumerator options and upper bound are documented by [RDKit](https://rdkit.org/docs/source/rdkit.Chem.rdEnumerateStereoisomers.html).

The adapter leaves process-wide stereo perception unchanged. In legacy mode,
unassigned stereochemistry involving tied ligand ranks in the non-isomeric
graph returns null counters with `legacy_dependent_stereo`. Modern perception
can enumerate the dependent test structure below. The bounded 256-entry process
cache keys on canonical isomeric SMILES, configuration signature, all effective
policy fields, the RDKit runtime version, and the observed perception mode.
Canonicalization removes atom-map labels and collapses removable nonisotopic
hydrogens while preserving stereo assignments, isotopic H and hydrides.
Allenes and other potentially stereogenic cumulenes return null counters with
`unsupported_stereochemistry` when adjacent double bonds have endpoints that
are both outside the terminal neutral oxo case. The guard leaves ordinary E/Z
alkenes, aromatic bonds, and carbon dioxide eligible for counting.

`polycyclic` requests embedding when the connected graph has at least two
independent cycles, measured as bonds minus atoms plus one. `always` requests
embedding for all enumerated candidates. The adapter uses ETKDGv3 with the
configured seed and one thread. An embedding failure returns null counters
with `embedding_inconclusive`. A disconnected structure returns
`multicomponent_input`. Relative CXSMILES `AND` or `OR` groups return
`unsupported_enhanced_stereo`. Absolute groups retain the same embedded
stereochemical constraints as their explicitly specified SMILES.
[RDKit Book on enhanced stereochemistry](https://www.rdkit.org/docs/RDKit_Book.html#support-for-enhanced-stereochemistry)

The following controls use RDKit `2026.09.3` and policy `1.0.0` with
seed `42` and `polycyclic` unless a row specifies otherwise. P is the number of
complete mirror pairs, C is the number of chiral members, and A is the number
of achiral members. Meso members contribute to A.

| Control | Input SMILES | Expected P, C, A or outcome |
|---------|--------------|-----------------------------|
| Tartaric acid | `O=C(O)C(O)C(O)C(=O)O` | 1, 2, 1 |
| Tartaric acid with one center specified | `O=C(O)[C@H](O)C(O)C(=O)O` | 0, 1, 1 |
| Selected pseudoasymmetric center | `CC[C@H](C)[C@H](O)[C@H](C)CC` | 0, 0, 1 |
| Unspecified dependent centers | `CCC(C)C(O)C(C)CC` | 2, 4, 2 with modern perception. Legacy mode returns `legacy_dependent_stereo`. |
| Selected (R)-2-butanol | `CC[C@@H](C)O` | 0, 1, 0 |
| Camphor graph with configurations unspecified | `CC12CCC(CC1=O)C2(C)C` | 1, 2, 0 |
| Selected D-camphor | `C[C@@]12CC[C@@H](C1(C)C)CC2=O` | 0, 1, 0 |
| Unspecified but-2-ene | `CC=CC` | 0, 0, 2 |
| Selected (E)-but-2-ene | `C/C=C/C` | 0, 0, 1 |
| Double bond and one tetrahedral center | `CC(O)C=CC` | 2, 4, 0 |
| Benzene | `c1ccccc1` | 0, 0, 1 |
| Disconnected acetaminophen and aspirin | `CC(=O)NC1=CC=C(C=C1)O.CC(=O)OC1=CC=CC=C1C(=O)O` | `multicomponent_input` |
| Invalid ring expression | `C1CC(` | `smiles_parse_failed` |
| Missing input | empty string | `missing_structure` |
| Tartaric acid with limit 3 | `O=C(O)C(O)C(O)C(=O)O` | `limit_exceeded` because the upper bound is 4 |

The graph controls derive their expected counts from symmetry and complete
reflection pairs. The adjusted tartaric control fixes one center, leaving one
chiral member and one meso member. The selected pseudoasymmetric center
has two opposite stereogenic ligands, and its reflected canonical structure is
the same. D-camphor uses PubChem CID 159055; the unspecified input is the
same graph written without isomeric annotations. RDKit CIP labeling verifies
the selected R configuration of 2-butanol and the pseudoasymmetric label.
[IUPAC Gold Book on pseudoasymmetric centers](https://goldbook.iupac.org/terms/view/P04921)
[D-camphor in PubChem](https://pubchem.ncbi.nlm.nih.gov/compound/159055)
[Acetaminophen in PubChem](https://pubchem.ncbi.nlm.nih.gov/compound/1983)
[Aspirin in PubChem](https://pubchem.ncbi.nlm.nih.gov/compound/2244)


## Pipeline Configuration

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_PIPELINE__BATCH_SIZE` | Fills `Settings.pipeline.batch_size` and the settings info view. Batch execution reads `pipeline.config.batch_size` from the pipeline YAML, not this variable | `100` | No |
| `BIOETL_PIPELINE__CHECKPOINT_INTERVAL` | Fills `Settings.pipeline.checkpoint_interval`. Checkpoint frequency during execution reads `pipeline.config.checkpoint_interval` from the pipeline YAML, not this variable | `1000` | No |
| `BIOETL_PIPELINE__STRICT_PREFLIGHT` | Block startup on Medallion preflight violations | `True` | No |
| `BIOETL_PIPELINE__RELAXED_DQ` | When True, DQ thresholds are relaxed for testing | `False` | No |
| `BIOETL_PIPELINE__MAX_CONCURRENT_BATCHES` | Maximum concurrent batch writes | `4` | No |
| `BIOETL_PIPELINE__HEARTBEAT_INTERVAL` | Lock heartbeat interval in seconds | `30` | No |
| `BIOETL_PIPELINE__SILVER_RESILIENCE_ENABLED` | Feature flag for adaptive resilience in Silver merge | `True` | No |
| `BIOETL_PIPELINE__HEALTH_CHECK_MODE` | Preflight health-check gate mode | `strict` | No |
| `BIOETL_PIPELINE__CONTROL_PLANE` | Root dictionary for control plane feature flags | - | No |
| `BIOETL_PIPELINE__CONTROL_PLANE__REQUIRED_PERSISTENCE_PROFILE` | Minimum persistence profile | `replay_ready` | No |
| `BIOETL_PIPELINE__CONTROL_PLANE__RUN_MANIFEST_ENABLED` | Create immutable run manifests before execution | `True` | No |
| `BIOETL_PIPELINE__CONTROL_PLANE__RUN_LEDGER_ENABLED` | Append run-ledger events for lifecycle and lineage | `True` | No |
| `BIOETL_PIPELINE__CONTROL_PLANE__CHECKPOINT_COMPATIBILITY_POLICY` | Resume behavior when checkpoint validation fails | `hard_fail` | No |
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY` | Root dictionary for Silver metadata atomic retry settings | - | No |

### Silver Resilience & Retry Policies

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY__ENABLED` | Atomic replace retry policy for Silver metadata sidecars | `True` | No |
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY__MAX_RETRIES` | Max retries | `20` | No |
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY__BASE_DELAY_SECONDS` | Base delay in seconds | `0.010` | No |
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY__MAX_DELAY_SECONDS` | Max delay in seconds | `0.250` | No |
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY__ADAPTIVE_BACKOFF` | Use adaptive backoff | `True` | No |
| `BIOETL_PIPELINE__SILVER_METADATA_ATOMIC_RETRY__JITTER_SECONDS` | Jitter in seconds | `0.010` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY` | Root dictionary for Silver merge retry settings | - | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY__ENABLED` | Commit conflict retry policy for Delta merge | `True` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY__MAX_RETRIES` | Max retries | `3` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY__BASE_DELAY_SECONDS` | Base delay in seconds | `0.250` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY__MAX_DELAY_SECONDS` | Max delay in seconds | `2.0` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY__ADAPTIVE_BACKOFF` | Use adaptive backoff | `True` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_RETRY__JITTER_SECONDS` | Jitter in seconds | `0.050` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT` | Root dictionary for Silver merge timeout settings | - | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__RETRY_ENABLED` | Dedicated retry controls for timeout | `True` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__MAX_RETRIES` | Max retries | `1` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__BASE_DELAY_SECONDS` | Base delay in seconds | `0.200` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__MAX_DELAY_SECONDS` | Max delay in seconds | `2.0` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__ADAPTIVE_BACKOFF` | Use adaptive backoff | `True` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__JITTER_SECONDS` | Jitter in seconds | `0.050` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__EXECUTION_TIMEOUT_SECONDS` | Default-profile execution timeout in seconds | `45.0` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__UNIT_EXECUTION_TIMEOUT_SECONDS` | Unit-profile execution timeout in seconds | `15.0` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__E2E_EXECUTION_TIMEOUT_SECONDS` | E2E-profile execution timeout in seconds | `600.0` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__PROFILE` | Retry profile | `default` | No |
| `BIOETL_PIPELINE__SILVER_MERGE_TIMEOUT__PLAIN_WRITE_PROCESS_ISOLATION` | Process isolation | `False` | No |

## Provider API Keys

### UniProt
| Variable | Description | Required |
|----------|-------------|----------|
| `BIOETL_UNIPROT_API_KEY` | Optional UniProt API key (higher rate limits) | No (public access by default) |

### OpenAlex
| Variable | Description | Required |
|----------|-------------|----------|
| `BIOETL_OPENALEX_API_KEY` | API key for production-like OpenAlex runs. This is the production access boundary, not only a higher rate limit. | Yes for production-like runs |


### PubMed
| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_PUBMED_API_KEY` | PubMed API key for higher rate limits | - | No |
| `BIOETL_DEFAULT_EMAIL` | Technical contact email via `Settings.default_email` (PubMed/NCBI tool id, Crossref/OpenAlex mailto / polite pool, and other biblio adapters). Pipeline YAML `source.email` overrides when set | `default@example.com` | No |

### Semantic Scholar
| Variable | Description | Required |
|----------|-------------|----------|
| `BIOETL_SEMANTICSCHOLAR_API_KEY` | Semantic Scholar API key | No |

### Crossref
Crossref polite-pool / mailto contact is **not** read from a `BIOETL_CROSSREF_EMAIL` environment variable. Runtime resolution uses `_resolve_biblio_contact_email()` → `pipeline_config.source.email` when present, otherwise `Settings.default_email` (set via `BIOETL_DEFAULT_EMAIL` above).

## Observability

Log output format is **not** controlled by a `BIOETL_LOG_FORMAT` environment variable. Runtime bootstrap (`logger_bootstrap` / observability builder) calls `configure_logging(json_format=True, ...)`, so JSON is fixed unless a caller passes `json_format` in code.

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_LOG_FILE` | Explicit log file sink override read by `logging_config._resolve_log_file_path`. Empty string disables the file sink; unset falls back to `reports/logs/bioetl.log` outside pytest | `reports/logs/bioetl.log` locally; empty in the Docker runtime (stdout) | No |
| `BIOETL_METRICS_PORT` | Prometheus metrics endpoint port | `8000` | No |
| `BIOETL_METRICS_ENABLED` | Flat `Settings.metrics_enabled`. Used only when `observability` is absent, and shown in settings info. Standard runtime bootstrap does not let this override `Settings.observability.metrics_enabled` | `True` | No |
| `BIOETL_METRICS_ADDR` | Prometheus metrics endpoint address | `0.0.0.0` | No |
| `BIOETL_OBSERVABILITY` | Root dictionary for observability settings | - | No |
| `BIOETL_PROMETHEUS_URL` | Optional Prometheus base URL for local HTTP probes | unset (`http://localhost:9090` loopback default in health/processed-records) | No |
| `BIOETL_OBSERVABILITY_PROMETHEUS_URL` | Prometheus base URL used by `metric_inventory_shared` live inventory queries | unset | No |
| `BIOETL_OBSERVABILITY_PROMETHEUS_TOKEN` | Optional Bearer token for authenticated Prometheus queries in `metric_inventory_shared` | unset | No |
| `BIOETL_OBSERVABILITY__METRICS_ENABLED` | Runtime metrics switch (`Settings.observability.metrics_enabled`). Metrics bootstrap and the observability builder read this field | `True` | No |
| `BIOETL_OBSERVABILITY__METRICS_SERVER_ENABLED` | Enable Prometheus metrics HTTP server (requires `metrics_enabled` to be active) | `True` | No |
| `BIOETL_OBSERVABILITY__METRICS_FAIL_FAST` | If True, exit with error when the metrics server fails to start. `resolve_metrics_fail_fast` (used by `maybe_start_metrics_server`) automatically enables fail-fast only when `env` is `prod`, `test_mode` is not `True`, and the field was not set explicitly; explicit `True` and `False` are preserved. `bioetl health server` passes the declared value and does not apply that override | `False` | No |
| `BIOETL_OBSERVABILITY__METRICS_RETRY_COUNT` | Total number of attempts (not additional retries) for transient errors when starting the metrics server | `3` | No |
| `BIOETL_OBSERVABILITY__METRICS_RETRY_DELAY` | Base delay in seconds for exponential backoff (`retry_delay * 2**attempt`) when starting the metrics server. Defaults use at most 3 attempts and wait 1s then 2s after transient errors | `1.0` | No |
| `BIOETL_OBSERVABILITY__TRACING_ENABLED` | Enable OpenTelemetry tracing | `False` | No |
| `BIOETL_OBSERVABILITY__ALLOW_NOOP_OBSERVABILITY_IN_PROD` | Allow NoOp observability in prod | `False` | No |
| `BIOETL_OBSERVABILITY__AUDIT_ENABLED` | Enable file-backed audit logging for Medallion write operations (`FileAuditAdapter` instead of `NoOpAudit`). This variable is not the forensic-grade persistence profile. Profile `forensic_grade` separately requires real audit plus a structured logger, tracing, and metrics, including outside prod; `BIOETL_OBSERVABILITY__ALLOW_NOOP_OBSERVABILITY_IN_PROD` does not waive that check | `False` | No |
| `BIOETL_OBSERVABILITY__AUDIT_BASE_PATH` | Optional override path for audit JSONL files. Unset (Python `None`) falls back to `<BIOETL_DATA_DIR>/output/audit` (`data/output/audit` with the default `BIOETL_DATA_DIR`). The environment string `None` is a path and does not select the fallback | unset | No |
| `BIOETL_PUSHGATEWAY_URL` | Pushgateway address for terminal metrics publication | unset | No |
| `BIOETL_OBSERVABILITY__DQ_MONITOR_ENABLED` | Enable data quality monitoring | `True` | No |
| `BIOETL_OBSERVABILITY__DQ_BASELINE_WINDOW` | Number of recent runs to use for baseline calculation | `7` | No |
| `BIOETL_OBSERVABILITY__DQ_Z_SCORE_THRESHOLD` | Z-score threshold for anomaly detection | `2.5` | No |
| `BIOETL_OBSERVABILITY__DQ_MIN_BASELINE_SAMPLES` | Minimum stored baseline length before z-score detection runs (`AnomalyDetector.detect`). Integer, range 1–10. Absolute thresholds are checked first and do not wait for this count. `bootstrap_dq_monitor()` assigns the value after the monitor is created | `3` | No |
| `BIOETL_OBSERVABILITY__DQ_COLD_START_RUNS` | Stored on `ObservabilitySettings` only (integer, range 0–20). `bootstrap_dq_monitor()` leaves the value unused, so early runs still emit absolute-threshold anomalies from `DQ_ERROR_RATE_MAX` and `DQ_QUALITY_SCORE_MIN`. Z-score detection waits on `DQ_MIN_BASELINE_SAMPLES` | `5` | No |
| `BIOETL_OBSERVABILITY__DQ_ERROR_RATE_MAX` | Maximum allowed error rate | `0.10` | No |
| `BIOETL_OBSERVABILITY__DQ_QUALITY_SCORE_MIN` | Minimum quality score threshold | `0.8` | No |

## Runtime Identity

| Variable | Description | Required |
|----------|-------------|----------|
| `BIOETL_RUNTIME_SOURCE_ID` | Opaque digest computed from the runtime root and mount roots and injected by `runtime_manager.py` | No |

## Report Enforcement

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_ENFORCE_REPORT_ROOT_MARKER` | Fail readiness closed when the run-report root marker is invalid | `False` (application); `1` (`True`) in `docker-compose.yml` | No |
| `BIOETL_REPORT_ROOT` | Run-report root override | unset | No |
| `BIOETL_DASHBOARD_DATA_ROOT` | Trusted base directory for the `dashboard_data` run-evidence alias | unset | No |
| `BIOETL_MANIFEST_CATALOG_INDEX_PATH` | Writable derived manifest-catalog index path | under data root for local listeners; `/app/logs/manifest-catalog-index/validated.v1.jsonl.gz` in Docker Compose | No |

## Windows + WSL Mixed Checkout

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_WSL_VENV_DIR` | WSL virtual environment directory | `$HOME/.venvs/bioetl` | No |
| `BIOETL_PYTEST_WINDOWS_XDIST_WORKERS` | Windows pytest worker count | `1` | No |

## Security Notes

### PII Security

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `BIOETL_PII_SALT_CURRENT` | Current salt for PII hashing | unset | No |
| `BIOETL_PII_SALT_NEXT` | Next salt for rotation | unset | No |
| `BIOETL_PII_SALT_ROTATION_ACTIVE` | Whether salt rotation is active | `False` | No |

The application reads `BIOETL_PII_SALT_ROTATION_ACTIVE` through `Settings`. Only callers that construct `Sha256PiiHasher` directly with `from_env()` use `BIOETL_SALT_ROTATION_ACTIVE`.

### API Security

- **Secrets**: Environment variables only (`BIOETL_{PROVIDER}_{KEY}`)
- **Never commit secrets**: Store API keys in `.env` file (gitignored)
- **Polite pools**: Some providers offer polite pools with email attribution
- **Rate limits**: API keys enable higher rate limits where available

## Configuration Files

- Main config: `.env` (machine-local, gitignored)
- Example config: `.env.example`
- Docker compose: `docker-compose.yml` (includes default env vars)

## Related Documentation

- [Getting Started Guide](../03-guides/getting-started.md#3-configuration)
- [Quick Start](../03-guides/quick-start.md#setup-3-minutes)
- [Security Policy](../../.github/SECURITY.md)
- [Docker Quick Start](../DOCKER_QUICKSTART.md)
