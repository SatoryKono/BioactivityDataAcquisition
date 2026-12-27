______________________________________________________________________

Version: 1.2.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
  Runtime profile: Local-Only single-instance (ADR-010), local filesystem storage, MemoryLock.
Last verified: '2026-12-17'

______________________________________________________________________

# IUPHAR Target Classification

## Inspect restored Composite subclasses for P6

Run `python -m scripts.ops target-qualification-tooling restore-subclasses`
with the following inputs from the same isolated candidate.

- `--attempt-root` points to the successful Composite attempt with its original
  Silver, Gold, review package and write admission.
- `--measurement` and `--measurement-sha256` identify the measured JSON and
  its independently recorded SHA-256. Use `--trace` for its pre-owner JSONL.
- `--parent-history` points to the pinned transitions.jsonl from #15350.
- `--output` must be a new directory outside the attempt.

The P6 snapshot contains 10,714 rows per layer. The tool checks 979 decisions
and restores only explicit empty arrays or singleton Unresolved enzyme subclass
arrays from the original review. It refreshes Silver content hashes and verifies
both Delta copies by ID. There are 754 changes. CHEMBL2111 and CHEMBL3039
already have Translocase. Recheck the original and proposed inputs under the
same write gate using the 552 formal approvals. The replay is diagnostic.
The output retains the original evidence, working subclass and HOLD decisions.

Inspect `parent-review.json` for historical candidates and unresolved changes,
`owner-recheck.json` for actual gate outcomes and `restoration.json` for the
per-ID comparison. A missing `summary.json` indicates an incomplete run.
Use a fresh destination for retries. Never publish these inspection copies as
qualified tables or use them to replace a campaign input. Rollback consists of
continuing to use the original attempt.

## Operating the V37 target writers

The deployment selects one operating authorization at
`reference/iuphar/operational-admission.json` under its active configuration
root. The default root is `configs/`, and `BIOETL_CONFIGS_ROOT` can select
another deployment root. It binds the approved
profile, executed acceptance and snapshot by SHA-256, the standalone
`3.7.0` and Composite Gold `1.7.0` contracts, and the logical Silver/Gold
table names for each writer. The temporary authorization from #14009 ends
when the approved EX-014/EX-015 record replaces it in the deployment. Keep a
single record during the switch. Before activation, verify the new record
against the destination pair and all three artifact hashes. An unreadable,
ambiguous or mismatched record stops new operational writes.

| Invocation | Before writing or verifying |
| --- | --- |
| Standalone or Composite operational enrich | Verify the bound acceptance and the current operating authorization before any writes. |
| Resume with pending operational target mutations | Repeat the same check against the persisted profile and the current authorization. |
| Resume verification of completed steps | Recheck the persisted dependency fingerprints. |
| Shadow | Use the shadow profile checks. |
| Dry run | Check profile dependencies and applicable contracts without requesting write admission. |
| Isolated exact replay or V36 qualification | Use the verified replay binding or the exact isolated V36 destination pair. |
| Isolated V37 and V4 qualification | Require an executed, profile-bound RF-008 receipt and a writer bound to its exact local Silver/Gold pair. Verify the corresponding Composite Gold contract before writing. |
| EX-013 acceptance qualification | Load the pinned qualification envelope with `require_acceptance=True`. |

The schema-2 receipt validates the declared bounded scientific scope and
requires `biological_accuracy_accepted: false`. The rollout authorization
binds the exact receipt bytes and grants a narrower permission to operate the
specified writers. A qualification receipt remains usable for qualification,
including when its profile is deferred for live writes.

## Offline review of disputed classes (RF-001)

For an offline comparison, keep the accepted v3 identity policy and set
`RunProvenance.rules_version` to `local-rules-2026.12.14-candidate` in the
classification kernel only. The operational adapter rejects this combination.
Replay the control with the original profile and its pinned rules. Do not
change the acceptance receipt, the operating authorization or the source tables.

The candidate keeps the original assertion in local evidence and reports
`requires_review` before publishing a supported local class. The
`class_review_*` conflict code distinguishes four reasons.

| Reason | Evidence to review |
| --- | --- |
| `class_review_receptor_relation` | The name describes binding to a receptor. Verify the role of the protein itself. |
| `class_review_channel` | Check a competing channel annotation, a primary-component GO function or the ryanodine receptor name against the exact subunit and species. |
| `class_review_nuclear_receptor` | A transcription factor name or a legacy local label needs independent nuclear receptor evidence. |
| `class_review_manual` | Reassess one of 26 disputed assertions against the exact accession, taxon, target and cited decision. Do not transfer a decision to every member of a cluster. |

The fixture in `tests/fixtures/iuphar/target-classification-rf001/` pins 113
manual and 20 keyword cases to their original component identities. Run
`python -m pytest tests/unit/iuphar_target_class/test_class_review_cohort.py tests/unit/iuphar_target_class/test_candidate_class_review.py`.
These cases test abstention pending independent review. They cannot establish
biological accuracy. A missing GO term alone never establishes a replacement
class. Preserve direct IUPHAR evidence and the V37 projection guard throughout
qualification.

## Offline decision validation (RF-002)

Use `CANDIDATE_REPLAY_V1` for a replay of standalone ChEMBL Silver.
Pass it as `replay_version` to `render_canonical_target_rows` or
`verify_qualification_silver_binding`. The projection keeps the 27 business
fields declared in the target hash policy. Do not supply a direct IUPHAR ID
column. A joined run uses the independently bound feature bundle.

Bind `candidate_reference` on the isolated `TargetClassificationRunState`
to `reference.verify_candidate_decision` with a separately loaded, accepted
V37 adapter. Use `joined_ec_sources=True` on the reference for Composite.
Replay from the original input before publishing evidence. The Composite
stage restores explicit nulls and checks all accepted fields, aliases and
source hashes before calculating any row hash. A reference mismatch rejects
the batch. Inspect the business keys and snapshot before repeating it.

For Silver and Gold contract checks, call
`build_candidate_decision_model(base, accepted)` with the V37 schema and
a map from ChEMBL target ID to reference projection. Create this map from
a fresh classification of the business input. Never derive it from columns
under test. Historical readers and the operational profile remain unchanged.
Omit the candidate bindings to return to the historical validation path.

The five records in `tests/fixtures/iuphar/target-classification-rf002/`
contain only the business fields. CHEMBL1785, CHEMBL1786, CHEMBL1807 and
CHEMBL3610 come from Silver version 0 of the 1,000-row control on 2026-12-14.
CHEMBL5216 comes from Silver version 22 of the 2026-12-07 cohort.
Run `python -m pytest tests/contract/test_target_candidate_decision.py tests/contract/test_target_candidate_reference.py tests/integration/composite/test_target_candidate_post_join.py tests/unit/infrastructure/adapters/iuphar/test_candidate_silver_replay.py`.

## Offline effective-class evidence review (RF-004)

Use `local-rules-2026.12.15-rf004-candidate` with a copy of the RF-003
Gold family candidate catalog and a freshly pinned profile digest. The adapter
accepts this profile for V37 replay without an acceptance receipt. Keep the
operating profile pinned to its existing version and use the original
catalog and profile together for the rollback control.

A catalytic source requires one protein with matching component ID, accession
and taxon. Symbols and GO annotations still undergo the existing family
checks. A single bound EC category can supply an enzyme class. Keep the
catalytic evidence separate from an established pharmacological class and
hold decisions with ambiguous or conflicting identity. Preserve the original
observed EC when the selected form is inactive or qualified names conflict
with the EC category.

Audit the result by target ID. Record the prior and candidate effective class,
the direct and local decisions, the EC and review reasons, and the source
versions. Count kernel decisions, projected Silver rows, and historical Gold
membership independently. Keep unresolved rows and revoked classes in the
review ledger with a next action. A provider annotation for a complex or a
gene alone is insufficient to lift a hold on a specific form.

## Offline working-subclass evidence review (RF-005)

Use `local-rules-2026.12.15-rf005-candidate` on a copy of the RF-004
reference profile and recalculate its digest. The loader admits this candidate
only for an unadmitted V37 replay. Use the prior profile and dictionary from
the same capture together when testing rollback.

RF-005 uses the RF-004 class decision and can resolve a rejected name inference
with an exact review when the official class is absent. A working subclass needs
a resolved parent and a reviewed target, primary component, accession and taxon.
The fallback applies when the official source supplied no bound target.
Identity conflicts, existing working assignments and protected rows retain their
earlier results. The working assignment records its sources and candidate status.

The bovine CHEMBL3041 record P79350 is a G protein-coupled receptor.
The exact-protein functional study supports that classification when GO
annotations also mention channels.
The bovine CHEMBL4271 record Q27963 belongs to SLC18, so the working values
are `SLC` and `SLC18`. CHEMBL3313 retains the recorded limitation on working
subgroup evidence. Compare `target_working_subclass`, `target_subgroup`,
`effective_subclasses` and `iuphar_subclasses` independently.
See [the bovine receptor study](https://pubmed.ncbi.nlm.nih.gov/10581406/)
and [the bovine transporter study](https://pubmed.ncbi.nlm.nih.gov/8307150/).

For Other Protein Target reviews, record the exact form and the established
parent before assigning a working group. A cyclin requires evidence for the
regulatory cyclin protein. Review cytokines and growth factors as ligands
with the appropriate active form. Verify the role of a regulatory subunit
on the component itself. For carriers, distinguish soluble ligand binding
from transmembrane transport. Preserve a reason for abstention when the
review cannot establish the group. A gene name, GO term or parent class
alone is insufficient.

Repeat the comparison by target ID. Keep the original missing rows, the
newly missing rows and the control Silver and Gold rows in distinct reports.
Record the rule, provider identity, component scope and source for each
candidate assignment. Report unresolved values in the effective array
separately from missing working subclasses.

## Extended release: activation protocol (EX-015)

This section describes the required future release, not an executed cutover.
The historical standalone configuration used the reviewed V2 policy in `enrich`
mode under table contract `3.1.0`. Keep the original V1 envelope at
`configs/reference/iuphar/2026.3.1/profile.json`, its snapshot, receipt and
raw dependencies byte-for-byte for historical replay and rollback. The extended model contracts in the source do
not by themselves activate a classifier, migrate physical tables, or admit a
profile. The current migration CLI and the V31 commands below must not be used
as evidence that a four-table V33 transition is supported.

For development only, the Python migration API can rehearse a V31 or V32 to
V33 bundle in a dedicated `reports/local/<occurrence>` tree. It requires
caller-supplied standalone and Composite candidates, binds the copied
configurations and table paths, pins their Delta identities and versions, and
journals the four table replacements followed by the Composite configuration
and finally the target configuration. It can restore the original bytes of
all six resources after promotion or an interrupted replacement.
For standalone V31/V32 sources, the candidate builder copies the original
Delta table and appends the V33 version, retaining its table identity and the
older log and data files present in the source. For all four tables,
validation requires the same table identity, the next Delta version and
matching hashes for every source file. The Python function
`build_target_rehearsal_from_replay` in the offline replay composition module
can also build Composite candidates from an integrity-pinned replay: it repeats
the merge, compares both outputs, validates the captured classifier decisions
and Silver hashes, then copies and extends the Composite Delta tables. It
preserves closed Gold rows and checks the resulting physical history. Supply a
real rehearsal binding, a fresh disjoint destination inside the occurrence and
an explicit row limit. A failed build leaves its partial occurrence for
inspection; do not reuse it. The caller must independently establish the input
cohort, source, profile and implementation provenance. This does not restore
versions whose files were already removed or authenticate the source.
The same development-only candidate build can be invoked with
`python -m scripts.ops.target_classification_migration rehearsal-build-composite`
and explicit `--plan`, `--rehearsal-root`, `--rehearsal-configs`,
`--rehearsal-data`, `--replay-bundle`, `--replay-sha256`, `--max-replay-rows`
and `--output`. The plan must specify an isolated V31/V32 → V33 transition and
the original and candidate paths for all four tables and both configurations;
the configs and data paths must be copied resources under the occurrence.
This command builds Composite candidates only; it does not prepare, promote,
roll back or activate the bundle. The digest pins bytes but does not
authenticate their origin.
Once all four candidate tables and both candidate configs exist, the separate
development-only `rehearsal-cycle` action of
`python -m scripts.ops.target_classification_migration` accepts `--plan`, `--rehearsal-root`,
`--rehearsal-configs` and `--rehearsal-data`. The plan also contains the frozen
`legacy_include_fields`. It resolves an isolated binding, prepares a journal,
promotes the copied bundle, checks each published Delta identity and version and
the journaled bytes of all four tables and both configurations, then rolls the
copies back and rechecks their original identities, versions and bytes.
On an exception or keyboard interrupt during promotion or its post-check, it
attempts rollback if the journal is still promoting or promoted and propagates
the failure. A process kill cannot run that handler. Keep the isolated occurrence
quiescent and preserve its journal; for a journal in `promoting` or `promoted`,
run `python -m scripts.ops.target_classification_migration rehearsal-recover`
with the same `--plan`, `--rehearsal-root`, `--rehearsal-configs` and
`--rehearsal-data`. Recovery verifies the occurrence and recorded binding,
restores the original bundle, and checks the four original Delta identities and
versions plus the original bytes of all six resources. It does not need either
moved candidate configuration to remain at
its old path. A changed binding, changed original bytes or missing external
dependency stops recovery. This procedure addresses a restarted process, not
durability after machine or disk loss. Failure to restore or verify is not a
successful rehearsal.
The rehearsal checks Composite row/history preservation, current profile and
Silver/Gold linkage. Its preparation and promotion steps do not authenticate
or revalidate the builder's replay and hashes, the full descriptor and evidence
closure, or live admission; using the builder does not change those limits.
For row-limited development diagnostics, the Composite merge builder can accept a
single-use `CompositeTargetReplayRecorder` with an explicit row limit. After a
successful data and evidence commit it exposes the observed classifier inputs
and pre-classification and pre-hash frames for separate replay and hash checks.
The offline `replay_assay` Python API also accepts that capture for
`composite_target`; it withholds the observations until the replay has compared
both output layers, written its verification receipt and closed storage. A
failed or cancelled replay discards them. This does not make the replay bundle
or observations trusted migration evidence.
The capture retains those values in memory and does not impose a byte limit.
These in-memory observations do not authenticate the input snapshot, profile,
implementation or persisted outputs and do not change migration admission.
Use only a binding resolved by `bind_target_rehearsal` against the actual active
configuration and settings; the storage API cannot authenticate a manually
constructed binding. A dedicated path alone does not prove it is inactive.
Keep the occurrence quiescent: filesystem checks do not prevent a concurrent
process from replacing paths after validation. External dependencies are
read-only during four-table rollback; a missing dependency stops recovery rather
than being rewritten. This rehearsal is not an activation receipt, an operator
cutover procedure, or permission to promote canonical tables.

The intended release closure is accepted source and admission policy → snapshot
→ candidate profile (without an acceptance receipt) → independent qualification
receipt → immutable final profile → external activation receipt. Keep the last
receipt outside the profile and its hash closure. Before any switch, verify the
actual final profile digest and every nested dependency, code and lockfile,
config, schema and normalization hashes, DQ and evidence bindings, and the
independent method/scope qualification and migration/rollback receipts. Do not
replace missing approvals, corpus strata, thresholds or executed evidence with
test results or fabricated values. The four-table migration engine, its CLI
contract and the final profile must exist and pass their gates before use.

During an authorized maintenance window, stop **all** affected writers and
readers of standalone and composite Silver and Gold. Back up and read back the
four physical tables, configurations and complete typed dependency closure.
Stage the full cohort and preserve closed Gold versions, their original
business values, historical hash/profile bindings and metadata. Validate
physical schemas, version pins, row and cohort counts, current and historical
keys, assay-to-target foreign keys, string-pair semantics and hashes against
the actual published versions, not just YAML or file existence. Delta commits
across tables are not atomic. Keep the window closed while the journalled
promotion, evidence finalization and post-checks run.

Inspect evidence manifests for completeness, run and profile ownership, and
the applied methods, species/entity/coverage scopes and limitations. Record an
external activation receipt naming the final profile and code pins, all four
published table versions, evidence and rollback location. Run the supported
CSV and XLSX export against those pinned Delta versions; read back the data and
manifest, verifying `source_columns` and version pins, all four new fields,
string IDs and type indices including leading zeroes, long text reassembly,
and null semantics. Use `--table-version` to select a specific Delta version;
the provenance sidecar records the version actually read and exported columns
after redaction. Supply an explicit timestamp for deterministic manifests:

```bash
python -m bioetl export chembl.target --layer silver --format xlsx --profile full \
  --table-version 0 --manifest-generated-at 2026-01-01T00:00:00Z \
  --output PATH_TO_EXPORT_DIRECTORY
```

For ChEMBL target XLSX, read the qualification workbook and sidecars from the
`full/` subdirectory. The default compact workbook omits evidence columns
and closed Gold rows. Omit the profile for CSV and Composite exports.
Replace the example version and timestamp with the recorded table version and
run timestamp. Repeat for both formats, layers and tables, without a row limit.
Only reopen readers after all post-checks pass.

If data commits but evidence finalization fails, the release is incomplete and
requires recovery (`recovery_required`), not a successful publication or an
assumed automatic rollback. Keep readers and writers stopped, preserve the
journal and diagnostics, and follow the validated four-table recovery or full
restore procedure. Restore all tables and bindings together and verify old
exact replay before reopening; closed historical versions must not be
reclassified with the new profile. Existing V31 rollback commands below do not
establish this extended recovery capability.

Track local tests, CI on the exact code SHA, bounded biological qualification,
migration rehearsal and live acceptance as separate results. Missing evidence
is `NOT_RUN` or blocked, never a passing result inferred from another category.

## Semantics baseline (RF-001)

Before changing rules or admitting enrich, use the RF-001 contract:

- Semantics: [`16-iuphar-target-classification-semantics.md`](../../04-reference/pipelines/chembl/16-iuphar-target-classification-semantics.md)
- Machine vocabulary: `src/iuphar_target_class/semantics.py`
- Baseline hashes: `data/iuphar_target_class/rf001/baseline_manifest.json`

`target_type` stays the ChEMBL object type; `iuphar_*`, `local_*`, and
`effective_*` remain separate layers. `source_unavailable` is not
`not_found`. `biological_accuracy_accepted` stays false unless proven.
Matched counts are not biological accuracy.

## UniProt identifier roles (RF-002)

Primary object accessions (`component_accessions` → kernel `uniprot`) are
strict exact-channel anchors. Auxiliary `target_xref_uniprot_ids` project to
`uniprot_xref` and only produce diagnostics (`unknown_auxiliary_uniprot` /
`auxiliary_uniprot_divergence`); they must not force false `ambiguous`.
Proven overlaps become `uniprot_equivalent` (evidence only).

- Roles: [`17-iuphar-uniprot-identifier-roles.md`](../../04-reference/pipelines/chembl/17-iuphar-uniprot-identifier-roles.md)
- Machine contract: `src/iuphar_target_class/identifier_roles.py`
- Policy pin: `data/iuphar_target_class/rf002/matching_policy.json`
- Matching policy version: `rf002-uniprot-roles-2026-11-23` (legacy merged
  anchors do not qualify this policy; RF-008 admits independently)

## Effective-class policy `hgnc-uniprot-channel-ec-v1`

For single proteins, the policy keeps the HGNC and primary UniProt priority
and resolves a supported ion-channel/enzyme class conflict as `Ion Channel`.
An ion-channel candidate blocks EC inference. Distinct valid first EC levels
give bare `Enzyme` (not `Enzyme.Multitarget`; subclass stays empty until a
reviewed multifunctional form). A single EC level fills a missing effective class
from the EC category, including for proteins outside IUPHAR species coverage.
Partial EC codes count when their first level is valid. The effective source
records `channel_priority` or `ec_rule`, and provider identity, annotation
status and evidence remain available for review.

Select the policy with `iuphar-snapshot-build --matching-policy-version
hgnc-uniprot-channel-ec-v1`. Its profile requires its own RF-008 acceptance
before use in `enrich`.

## Effective-class policy `hgnc-uniprot-name-ec-keyword-v1`

This version uses a same-species HGNC or primary UniProt match first, then a
unique exact provider full name with compatible identifiers. Without a
resolved provider class, a valid EC code supplies the effective class.
Preliminary EC entries such as `3.1.26.n2` use the confirmed numeric levels.
With a valid EC, synonyms are excluded from matching and cannot block the EC
result. Without a valid EC, a unique same-species synonym can match when
known identifiers are compatible and the gene symbol or Gene ID corroborates
the match. The multi-category EC and ion-channel
precedence rules still apply.

If the identity and EC routes yield no result, standalone functional words
in the target name can assign a local effective class with
`effective_source=keyword_rule`. Conflicting keyword classes remain
unassigned, except for ion channel versus enzyme. This fallback can also
classify single proteins outside the IUPHAR species coverage. Keyword
evidence records the word and the input name.

Select this version with `--matching-policy-version
hgnc-uniprot-name-ec-keyword-v1` at build time. The resulting profile
requires its own RF-008 acceptance for `enrich`.

## Effective-class policy `hgnc-uniprot-name-ec-keyword-tf-v1`

This version adds a project-specific label for a target name identifying a
transcription factor. It fills an empty effective class with
`Receptor.Nuclear receptor` after the ranked identity, EC and existing
keyword rules. It applies to single proteins across species. Names describing
related proteins, including factor-binding proteins, proteases and complex
subunits, do not trigger the transcription-factor rule. The result records
`keyword_rule` as its effective source. This profile requires its own RF-008
acceptance for `enrich`.

## Effective-class policy `hgnc-uniprot-reviewed-target-class-v1`

This V31 policy requires a known taxon for direct identity. A unique same-species
HGNC or primary UniProt candidate takes precedence over text. Two incompatible
confirmed anchors retain `identity_conflict`. A unique compatible full name is
eligible when direct anchors provide no result. A corroborated synonym is used
only when no valid EC exists. A single EC category fills an empty class or
refines an EC-only generic `Enzyme`; distinct EC categories yield bare
`Enzyme`, with supported ion channels retaining priority.
Functional keywords can fill an empty class even when a direct IUPHAR ID
exists. The transcription-factor rule again applies only to empty classes.
Single proteins outside the snapshot's species can receive a local class.

Provide the independently reviewed JSON to the snapshot builder using
`--matching-policy-version hgnc-uniprot-reviewed-target-class-v1`,
`--reviewed-inputs`, and `--reviewed-inputs-sha256`. The document has artifact
`bioetl_iuphar_reviewed_inputs` and `schema_version: 1`:

- `supplemental_source_sha256` maps the names of the reviewed CSV sources to
  their digests. When supplying supplemental rows, supply both original CSVs
  in `--supplemental-csv-dir`. The builder copies the bytes into the snapshot
  and the loader rechecks them against the review. `targets.json` and the
  official projection audit remain reproducible from official acquisition.
- `supplemental_targets` contains independently reviewed provider target/species
  payloads. Each requires a `reviewReference` and a primary UniProt or human
  HGNC anchor. Official variants and existing official anchors take priority.
- `local_classes` contains approved rows with `target_chembl_id`, `taxon`,
  `primary_uniprot`, `effective_class`, `origin` (`manual_review` or
  `ortholog`), and `review_reference`. The exact three-field identity must
  match. This last stage fills an empty class without creating a direct
  IUPHAR identity. Rows with conflicting strong identifiers stay in review.
  Keep orthology evidence tied to both proteins and species in the cited record.

The classifier emits the evidence for each applied assignment. This policy
requires its own executed RF-008 acceptance and the pinned reviewed inputs for
`enrich`.

## Effective-class policy `hgnc-uniprot-reviewed-target-class-v2`

V2 runs the complete V1 policy first, including its reviewed assignments.
For an eligible single protein whose effective class is still empty, it
looks for the literal substring `exchanger` in the ChEMBL preferred name
(`pref_name`), ignoring case. A hit assigns the exact local and effective
class `Transporters.SLC superfamily of solute carriers` with
`effective_source=keyword_rule`. The evidence records the matched term and
the preferred name. Synonyms and descriptions are outside this rule's scope.
The IUPHAR identity, direct class, and match status retain their existing
provenance. For example, an exchanger already classified by EC as
`Enzyme.Oxidoreductase` keeps that class.

Use the V2 matching-policy version when building its profile and obtain a
separate executed RF-008 receipt for enrichment. Use the V1 envelope and
its original digest to replay V1 results.

The RF-008 run `20d4a6f3-5fae-4502-a1f4-4d822af07e09` passed all 70
frozen reference cases. The new local assignments cover `CHEMBL2865`,
`CHEMBL3770` and `CHEMBL3879868`. The EC-derived class for `CHEMBL3714292`
was preserved. The receipt qualifies this reference cohort.

## Effective-class policy `hgnc-uniprot-reviewed-target-class-v3`

The shared configuration selects v3 for standalone, workflow and post-join
composite target runs. After v2, an unresolved single protein can receive a
qualified local class when its ChEMBL target, primary component, accession,
taxon, rule and normalized input fingerprint match the pinned approval. A
competing class or ambiguous primary symbol enters review. The evidence
preserves the rule, its source reference and the observed component features.

RF-008 run `d6ce6bb2-61d0-43b4-aecd-074cd03e5ecf` passed on 99 frozen
cases, with 23 rule witnesses and six retained empty classes. Historical
replay selects `profile.json` for v1 and `profile-exchanger-v2.json` for v2
with their original digests.
The frozen inputs and native proof can be verified and replayed in another
directory using the [bounded RF-008 replay bundle](../../../data/iuphar_target_class/gold-qualification/rf008/README.md).

### Offline species candidate for 2026.3.1 (RF-003)

Build in a fresh directory. This command pins the original coverage review,
both supplemental CSVs, the Gold registry and the independent UniProtKB
response. It leaves the active profile and acceptance receipt untouched.

```bash
ref=configs/reference/iuphar/2026.3.1
python -m scripts.engineering.qa iuphar-snapshot-build \
  --acquisition "$ref/sources/acquisition/acquisition.json" \
  --acquisition-sha256 bae61522358800cd2e090524fc2d5517fadcf9784418373cb736b479003b1d02 \
  --coverage "$ref/sources/coverage/coverage.json" \
  --coverage-sha256 b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e \
  --matching-policy-version hgnc-uniprot-reviewed-target-class-v3 \
  --reviewed-inputs "$ref/reviewed-inputs.json" \
  --reviewed-inputs-sha256 18ebd722d13b7bee3db3397d356d9f414276e917ec87a8ef8a2cfe37a3b5f6a1 \
  --supplemental-csv-dir "$ref/sources/reviewed" \
  --gold-family-approvals "$ref/gold-family-approvals-v3.1.json" \
  --gold-family-approvals-sha256 b172a2ed38ccdb32a5dbaca9c61d16d6694f3ca795fdfccf42f66cdc8b95eac8 \
  --species-review tests/fixtures/iuphar/target-classification-rf003/species-review.json \
  --species-review-sha256 357a84021eb6210f00812f293055837c11854ee176337d4e854405f5cf1a52d3 \
  --output-dir reports/quality/iuphar-rf003-local/reproduction
```

Repeat with a second unused destination and compare each relative path and
digest. Expect snapshot `de4d881283e127f48ec25dc61b805e6af0c3f36fa321a325ab99a155b254b745`
and profile `1b72295f4914416f11f7f9c9f4bf22114b87cc94b5ebf44e4ab5c13e00b117a1`.
For offline inspection call `load_profile` with the generated `profile.json`,
that expected profile digest and `require_acceptance=False`. Reload recomputes
the species ledger, targets and audit from the pinned inputs. Normal enrich
rejects this candidate. Omitting both species options reproduces the original
snapshot with a separate unaccepted profile. Both historical Gold registry
names remain supported. Use the existing accepted v3.1 profile for rollback.

The new projection rule is `gtopdb_target_species_candidate_v1`. The profile
retains the existing classification catalog and all 324 Gold approvals.
The RF-001 rules are a separate offline replay. No Gold schema, matching policy
or reviewed scope changes in this build.

| Scope | Candidate result |
| --- | --- |
| 3,390 CSV records, 3,304 objects | 9,912 object and taxon decisions in `variant-ledger.json` |
| 3,154 included objects | 9,057 projected variants, 405 missing species identities |
| 150 excluded objects | 450 excluded pairs, including 213 complex or subunit pairs |
| UniProtKB 2026_04 | 20 entry names resolved and three competing accession sets narrowed. 7,776 exact accession and taxon keys, zero cross-object collisions. 1,283 variants still lack an accession. |

UniProtKB responses and their request URLs are frozen in the two RF-003
fixtures. Treat entry names as evidence only. Require an exact entry name,
taxon, primary gene symbol and a unique reviewed primary accession. Retain
the raw token and leave an unresolved identifier empty. A new review of
the source scope is required before admitting new object and species pairs.

For distinct primary accessions under one symbol, require a complete
response and one reviewed match for the taxon and gene. A synonym requires
a matching GeneID. A conflicting GeneID vetoes a symbol match. Preserve
the original list in the ledger. Without a unique supported record, keep
the independently supported gene and leave the accession list empty.
Forms of one primary accession remain together for objects 322 and 2903.

- Rat object 1360 retains P30099. P30100 belongs to Cyp11b3.
- Mouse object 1425 retains P0C871. P0C872 identifies Jmjd7.
- Mouse object 3229 retains P62838 by Ube2d2a and GeneID 56550.
  The P51669 response lacks independent species and gene evidence.
- Object 34 has a unique human identity. CHEMBL227, CHEMBL263, CHEMBL329
  and CHEMBL5741 have independent accession and GeneID support. Rodent
  fields have multiple values. In rat the accession and gene symbol orders
  differ, so positional pairing would invert the assignments.
- Object 2997 has unique human and rat identities and two mouse candidates.
  CHEMBL1649053 and CHEMBL4523182 remain outside the current review.
- Object 803 has multiple genes for all three species. Object 3348 mixes
  mouse and human symbols in the human record. All four objects retain
  their exclusions, including the five individually unambiguous pairs.
- The eight alternative matches remain auditable separately from exact raw
  accession matches. The frozen ChEMBL Silver version 22 extract binds
  all 14 examples to a component, taxon and accession. The three unreviewed
  alternative entries A6IZR3, Q6TY19 and G3V673 do not qualify as corrections
  for raw entry names. In particular CHEMBL5139 has TSPO gene evidence but
  B1AH88 differs from P30536. Two rat Adamts5 entries map to one object.
  Preserve the reviewed BSG supplement, the JUN versus CDK5R2 ambiguity
  and both TRPM6/7 family paths (78 and 471).

## Trigger

Use this runbook to validate an offline IUPHAR classification dependency,
run shadow acceptance, or migrate the shared `chembl.target` tables to the
additive 3.1.0 contract. The feature is configured on `chembl_target`; it has
no dedicated workflow or pipeline CLI flag.

## Impact

Ordinary target runs load the checked-in RF-008 profile in `enrich` mode with
physical table contract `3.1.0`. Direct runs, workflows and the composite
post-join stage verify the pinned dependency before writing Silver or Gold.
Exact replay restores the mode and inputs recorded for the parent run.
The historical dictionary
is an unqualified legacy source with unresolved classification disagreements.
Retrieving official export bytes and passing software tests does not approve a
snapshot's coverage or reference cases. Require the actual acquisition,
independent scope review, and executed acceptance artifacts below before
promotion. Historical reports and synthetic fixtures establish no biological
accuracy or reviewer approval.

The configuration applies to every writer of the same Silver/Gold target
tables: direct `chembl_target` runs and workflows `chembl_baseline`, `chembl_core`,
`chembl_reference_pack`, `chembl_target`, and
`chembl_target_protein_classification`. These writers must use one compatible
configuration and contract during a deployment.

| Mode | Business rows and hash policy | Required dependency |
| --- | --- | --- |
| `"off"` | Historical replay of V30, contract 3.0.0 | Parent configuration |
| `shadow` | Unchanged V30, contract 3.0.0; separate classification evidence | Pinned profile envelope and snapshot |
| `enrich` | V31, contract 3.1.0, unless `table_contract` explicitly selects `3.2.0`; nine additional nullable business columns enter the explicit hash scope. `3.2.0` also persists source type, completeness, family ids, subclasses, structured paths, local status and rule ids, effective subclasses, conflict codes and evidence refs | Admitted, publishable scoped snapshot and executed V2 reference acceptance; compatible physical tables |

The registry's current identity remains 3.0.0. Publishing the
[V31 contract](../../04-reference/contracts/gold/chembl_target_v3.1.json) does
not promote production or enable generic dual writing. Physical contract
`3.2.0` is selected only by an explicit `table_contract`. It keeps the nine
V31 columns and adds canonical JSON detail. Computational
`classification_schema_version` stays on the loaded profile and may remain
`3.1.0`. Existing V30 and V31 tables are not migrated by selecting `3.2.0`.
`off` and `shadow` reject `3.1.0` and `3.2.0`. `enrich` rejects `3.0.0`.

## Delivery boundaries

These boundaries match the wired code. A green local test, a shadow
configuration, and an enrich configuration are different outcomes. An enrich
configuration plus an isolated run does not migrate the canonical V30 tables.
Promotion is only the migration procedure below.

### Base `chembl_target` and a composite target

Classification runs inside the `chembl_target` transformer, on the business
projection that transformer builds from the ChEMBL target record: `target_id`,
`target_type`, `taxonomy_id`, `organism`, `pref_name`, component accessions,
UniProt cross-references, EC numbers, and protein/gene synonyms. `shadow`
returns that business row unchanged. `enrich` merges the nine projection
fields into it. `"off"` does not bind a classifier.

With an enabled profile, `composite_target` also classifies after its dependency
joins, using the pinned workflow configuration when present. Historical replay
without a saved target classification configuration leaves the post-join
classifier disabled. Before creating replay output, the replay checks that the
captured required-table declaration matches the restored seed and successful
dependency/enricher selections. This check does not authenticate the capture or
establish the complete migration cohort. A composite target record can hold
fields the standalone projection never sees. The kernel reads
`gene_symbol` and `gene_id` only when they are already on the business row.
The `chembl_target` extractor leaves these fields and `keywords`, `predicted_l1`,
and `predicted_l2` unset.

The kernel primary UniProt channel uses `component_accessions` and joined
`uniprot_accession`. Auxiliary `target_xref_uniprot_ids` remain diagnostic;
overlaps with primary accessions are recorded as equivalent evidence.

`chembl_target_protein_classification` is a different pipeline. It is not this
IUPHAR classifier. Workflows that write the same Silver/Gold target tables
still share the one `chembl_target` configuration.

### Stage signs and statuses

Eligibility failures stop the affected row before classification. The reasons are
`unsupported_target_type` (any type other than `SINGLE PROTEIN`),
`invalid_taxonomy_id`, `unsupported_taxon`,
`missing_taxonomy_for_known_organism`, and `taxonomy_name_conflict`. Those
rows are `not_applicable` and do not receive a direct class.

`unsupported_taxon` is an eligibility failure for the legacy and anchor-only
policies. The channel-EC policy can admit an out-of-coverage single protein
with a valid EC; ranked policies can also admit an unambiguous name keyword.
For these admitted rows, provider matching remains `source_unavailable` with
an `unsupported_taxon` diagnostic, while `effective_class` may be assigned by
`ec_rule` or `keyword_rule`. Other eligibility failures still stop the row.

Match status is `matched`, `ambiguous`, `not_found`, `source_unavailable`,
`insufficient_input`, `identity_conflict`, or `contract_error`.

For matching policy `hgnc-primary-uniprot-priority-v1`, an unambiguous
same-species HGNC or primary UniProt hit confirms identity. Name and synonym
hits remain in candidate evidence and cannot veto that result. Disjoint HGNC
and primary UniProt hits produce `identity_conflict`. HGNC is a direct
identifier only for human targets. This policy is opt-in through
`iuphar-snapshot-build --matching-policy-version` and requires its own
acceptance receipt before use in `enrich`.

Annotation status is `available`, `partial`, `unmapped_type`, `conflicting`,
or `not_available`. A `partial` annotation can still carry a coarse direct
class. Local inference does not fill `iuphar_class`.

The wired local policy publishes EC, L1/L2, and free-text rules. Class support
from EC is attached only for rules whose family is `ec_class` and whose input
condition is `ec_category=<n>`. The standard EC rules use family `ec`, so they
do not supply `local_class`. Keyword support requires family `annotation` and
an exact `keyword_id=` condition; the standard policy has no such rule. Free
text, including the substrings kinase, channel, and zinc finger, stays a
manual-review candidate. L1/L2 values on a kernel row are passed with unknown
provenance, so they stay candidates and do not assign `local_class`.

Local status from the wired assembler is `supported`, `not_supported`, or
`conflicting`. The decision table also accepts `candidate_only`.

Decision status is `resolved` or `requires_review`. `contract_error` is a
conflict code, not a third decision status.

Batch status is `empty`, `rejected`, or `processed`.

An acceptance receipt status is `PASS`, `FAIL`, or `BLOCKED_INPUT`. A check
that did not run stays `NOT_RUN`. `PASS` qualifies only the supplied scope.
`biological_accuracy_accepted` stays false. A V2 receipt records
`scientific_status: bounded_reference_cases_only`.

Stage-5 comparison with M is measured only when the stage-0 reference contains
M rows. An empty M set returns `measured: false` and does not invent counts.
That comparison is not biological acceptance. Policy gold cases remain
unconfirmed.

### Snapshot, export, and API key

New snapshots use `gtopdb_target_species_payload_v2` and
`annotation_capability: family_only`. The builder does not invent a direct
target type. `admission_complete: true` with `complete: false` is a bounded
snapshot: targets outside the reviewed scope stay `source_unavailable`, not
negative matches.

Hierarchy paths and subclass fields stay on the kernel result and in evidence
`classification.json`. The nine V31 business columns do not carry them.
Standard table export, including XLSX, writes the persisted table columns. It
does not reconstruct kernel paths that were not stored on the row. An enrich
table is required before those nine columns exist to export.

Shadow, enrich, acceptance, and migration read a pinned local snapshot.
Cohort export reads a frozen normalized ChEMBL target Silver file and does
not require that snapshot. None of these steps call the Guide to Pharmacology
API or require `GTP-API-Key`. The optional HTTP adapter omits that header when no key is
configured. The stage-1 policy records `api_key_required` as a documentary
note; it does not block stages 0–3. Do not add a key to the repository or to
an `.env` file for this procedure.

### Separated verification files

`iuphar-target-acceptance` writes `acceptance.json` and three siblings. Each
file is created only when that name is absent. A later run uses a new output
directory. None of the three copies another file's status:

| File | Contents |
| --- | --- |
| `classification-verification.json` | Stage-0 admission, reference cases, evidence integrity, and semantic determinism, with the run, profile, and snapshot bindings |
| `m-parity-report.json` | Stage-5 comparison with M. This command supplies no M rows, so `measured` stays false |
| `proof-verification.json` | Pipeline-integration status and proof/report digests. `ci.status` stays `NOT_RUN` unless a separate CI receipt names the head SHA. A local exit code is not that receipt |

Exit 0 still means the acceptance receipt status is `PASS`. It does not mean
CI ran, and it does not mean biological accuracy was accepted.

## Preconditions

- Work from the repository root using the native Windows interpreter
  `.\.venv-win\Scripts\python.exe`, or the prepared local interpreter on other
  platforms. The commands below use PowerShell.
- Preserve existing data, configuration, reports, and evidence. Leave `.env`
  files unchanged throughout this procedure. No API key is required.
- Keep the existing target eligibility filters. This integration does not
  expand the pipeline to protein complexes or change baseline cohort selection.
- For preparation, promotion, or rollback, stop and quiesce all writers listed above and
  hold the maintenance window until both tables and their configuration agree.
  The migration helper additionally refuses recognized managed writers; this
  does not replace the operator's check for other processes.

## Procedure

### Configure the pinned dependency

The canonical setting is under `pipeline` in
`configs/entities/chembl/target.yaml`:

```yaml
pipeline:
  target_classification:
    mode: enrich
    table_contract: "3.1.0"
    snapshot_manifest: configs/reference/iuphar/2026.3.1/profile-gold-family-v3.json
    snapshot_manifest_sha256: "3b973ee18f02cbd59e22a943aebc1b8098c2d7061b39af0e6b2a106e88a374fe"
```

The profile directory includes the acceptance receipt, snapshot and pinned input
files used by the runtime. Git preserves their exact bytes across checkouts.

For shadow validation, prepare a separately reviewed configuration with:

```yaml
pipeline:
  target_classification:
    mode: shadow
    snapshot_manifest: data/input/iuphar/APPROVED_BUNDLE/profile.json
    snapshot_manifest_sha256: "REPLACE_WITH_SHA256_OF_PROFILE_JSON_BYTES"
```

These are placeholders, not a runnable or approved configuration. Despite its
name, `snapshot_manifest` points to the **profile envelope**, not directly to
the snapshot manifest. A relative path is resolved from the repository/configs
root's parent. Its digest is the lowercase, 64-character SHA-256 of the exact
profile bytes. Calculate a file digest with:

```powershell
(Get-FileHash -Algorithm SHA256 'PATH_TO_PROFILE_JSON').Hash.ToLowerInvariant()
```

The profile has this structure; all references are relative to its directory,
must stay inside that directory, and bind exact bytes:

```json
{
  "artifact": "bioetl_iuphar_profile",
  "schema_version": 2,
  "snapshot": {"path": "snapshot.json", "sha256": "SNAPSHOT_SHA256"},
  "acceptance": null,
  "normalization_version": "bioetl-iuphar-input-v1",
  "rules_version": "local-rules-2026.11.23",
  "classification_schema_version": "3.1.0"
}
```

New snapshots use artifact `bioetl_iuphar_snapshot`, schema version 2, and
format `gtopdb_target_species_payload_v2`. The official wide CSV can contain
multiple records for one public target ID and Human/Rat/Mouse annotation
columns. The builder retains the public ID and derives separately checked
species variants; it does not choose the first record or collapse taxa.
This export provides `annotation_capability: family_only`. The builder does
not manufacture a direct target type, and an available family can yield a
coarse direct class with annotation status `partial`. RF-005 keeps that
capability: subclasses and all intact `root_to_leaf` hierarchy paths are
persisted from the approved dictionary and merged multi-parent family graph
without claiming full direct-type coverage. See
`data/iuphar_target_class/rf005/coverage_matrix.json`
and the path policy notes in
[16-iuphar-target-classification-semantics.md](../../04-reference/pipelines/chembl/16-iuphar-target-classification-semantics.md).

Supply a pinned `bioetl_iuphar_acquisition` receipt containing the release,
timezone-bearing retrieval time, source format, and every raw artifact's
relative path, HTTPS source URL, SHA-256, and byte count. Supply a separate
`bioetl_iuphar_coverage` receipt binding that acquisition, explicit included
IDs, species/family scope, exclusions with source-record rationales, and raw
row/public-target/species-variant counts. Its `bioetl_iuphar_scope_review`
artifact must independently bind the acquisition and exact scope digest.
The source-derived projection and audit are recomputed during loading;
manifest flags alone cannot establish admission.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.engineering.qa iuphar-snapshot-build `
  --acquisition 'PATH_TO_ACQUISITION_JSON' `
  --acquisition-sha256 'ACQUISITION_SHA256' `
  --coverage 'PATH_TO_REVIEWED_COVERAGE_JSON' `
  --coverage-sha256 'COVERAGE_SHA256' `
  --output-dir 'NEW_SHADOW_SNAPSHOT_BUNDLE_DIRECTORY'
```

The output includes the frozen sources/review, targets, projection audit,
snapshot, and a shadow profile with `acceptance: null`. Keep all files.
V1 snapshot/profile validation remains available for historical compatibility;
new enrich admission uses V2 source and acceptance contracts.

`admission_complete` means the declared, independently reviewed scope is
complete for admission. `complete` means global identity/absence coverage.
A family-only bounded snapshot can have `admission_complete: true` and
`complete: false`: unrepresented targets must retain `source_unavailable`,
not become negative matches. `enrich` requires admission completeness,
publication evidence, and the matching V2 acceptance receipt. Neither a
caller-supplied boolean nor an unverified provider version qualifies it.

Workflow dependency preflight pins and checks the target configuration and
profile before the first workflow step, including `chembl_baseline` assay
ingestion. It considers pending pipeline writers and declared target-mutating
transform steps at their actual destinations, including transform-only and
resumed execution. Already completed steps and dry runs do not count as
pending writes; dependency verification remains distinct from new-write
admission. Target preflight rechecks the pinned bytes and both actual writer
destinations before a backfill can clear target outputs. A V30 destination
blocks `enrich`; a V31 destination blocks `off`/`shadow`; partial or unrecognized
table schemas require recovery. Empty candidate destinations are allowed.
Destructive `backfill`/`rebuild` against an existing V31 table is rejected,
including limited campaigns. Rebuild into empty candidate destinations and
use the paired migration procedure to replace the canonical bundle.

### Interpret classification and evidence

| Column | Meaning |
| --- | --- |
| `iuphar_target_id` | Matched IUPHAR identity, separate from the ChEMBL target ID |
| `iuphar_class` | Direct class supported by the frozen IUPHAR payload |
| `iuphar_match_status` | Identity-resolution outcome |
| `iuphar_annotation_status` | Completeness of the provider's direct annotation |
| `local_class` | Separate local rule result |
| `effective_class`, `effective_source`, `decision_status` | Existing resolver decision and its source/status |
| `target_class_profile_sha256` | Exact profile identity used by this enriched row |

Local EC/L1/L2 inference does not fill `iuphar_class`. A direct annotation with
status `partial` can still support a coarse direct class; retain that class
and distinguish annotation completeness from identity resolution. Do not turn
an ambiguous, unavailable, or unsupported input into a fabricated direct class.

Evidence is stored under the configured data root:
`output/control/target_classification/<run_id>/`. Each batch/row directory
contains `classification.json`, `evidence.json`, `candidates.json`,
`components.json`, `diagnostics.json`, `metrics.json`, and a row manifest.
The completed run's `manifest.json` binds every artifact's SHA-256, the run,
profile, snapshot, mode, row identities, and row count. Conflicting retries are
rejected. The application publishes row evidence after successful row
finalization and completes the run manifest after data writes finish.

Check evidence IDs against their referenced records and frozen payload hashes.
Keep run/batch clocks and evidence paths outside business content hashing.
V31 hashes include the nine columns above; V30 hash scope remains unchanged.
Subclass lists and hierarchy paths are not part of those nine columns.

### Freeze a canonical cohort and its evidence

Stage0 V2 assigns every copied material an explicit `cohort` or `evidence`
role. Executable source selection must equal the complete cohort set;
reference documents, raw inputs, and ledgers stay evidence. Every copy is
hash-checked, including evidence that is not an execution input. Provenance
claims may bind either role. The historical V1 publisher and reader retain
their original contract.

Export only a frozen normalized ChEMBL target Silver CSV or Arrow IPC stream
with schema tag `chembl.target.normalized_silver.v1`. Required fields are
`target_id`, `target_type`, `taxonomy_id`, `pref_name`, `organism`, and
`component_accessions`. Each row needs a unique `CHEMBL` target identity,
`SINGLE PROTEIN` type, and a confirmed canonical positive ASCII TaxID in
`taxonomy_id`. The exporter rejects missing TaxIDs, species names in that
field, guessed eligibility, importer-reserved fields, and pre-existing
classification output fields.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops iuphar-target-cohort export `
  --source 'PATH_TO_FROZEN_NORMALIZED_TARGET_CSV' `
  --source-sha256 'RAW_SOURCE_SHA256' `
  --source-format chembl_target_silver_csv_v1 `
  --source-schema-version chembl.target.normalized_silver.v1 `
  --mapping-approval-reference 'ACTUAL_TECHNICAL_MAPPING_REFERENCE' `
  --environment 'ACTUAL_ENVIRONMENT' `
  --output-dir 'NEW_CONVERSION_DIRECTORY'
```

For the standalone RF-005 shadow profile, pass
`--standalone-ec-matching-policy hgnc-uniprot-reviewed-target-class-v3`
to the cohort export. The converter applies the same component-identity-only EC
preparation and matching policy as that profile. The conversion ledger records
both choices for replay.

Use `chembl_target_silver_arrow_ipc_v1` for a frozen Arrow IPC stream. A
separately confirmed provider-ID column can be declared with
`--direct-iuphar-id-column`; a ChEMBL target ID must never be passed as that
column. The shared adapter projection produces `bioetl_target_kernel_csv_v1`
with stable row IDs `chembl.target:<target_id>` and canonical TaxID in the
kernel's `organism` field. The output preserves `raw-source.bin`, `cohort.csv`,
and `conversion-ledger.json` with separate raw/canonical hashes, byte counts,
row identities, and per-row hashes. Duplicate target IDs stop conversion and
leave a rejected diagnostic ledger; the exporter does not select one duplicate.
The technical mapping reference grants no biological or eligibility approval.

Create a Stage0 request JSON with `cohort_id`, `approval_reference`,
`environment`, and `materials`. Each material declares a workspace-relative
`source_path`, `source_sha256`, `role`, and `format_version`. Each cohort
material additionally needs `target_kind: "protein"` and
`conversion_ledger_source` naming a separately copied evidence material.
Copy the ledger and its exact raw source as evidence; additional review
documents may also be evidence. Both roles may appear in `provenance_claims`
using the existing claim contract.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops iuphar-target-cohort stage0 `
  --request 'PATH_TO_REVIEWED_STAGE0_V2_REQUEST_JSON' `
  --repo-root 'D:/github/BioactivityDataAcquisition' `
  --output-dir 'NEW_STAGE0_OCCURRENCE_DIRECTORY'
```

Retain `manifest.json`, `cohort_manifest.json`, `conversion_ledgers.json`,
content checks, provenance map, stage report, and every copy. Stage0 verifies
ledger/raw/canonical byte bindings and row hashes. Its report explicitly
records no biological acceptance. Publish a separate occurrence when any
input changes; do not replace an earlier occurrence.

For an isolated candidate qualification supplied to migration preparation,
`CandidateQualificationInput` also requires the pinned `frozen_inputs`
manifest from `freeze_target_inputs`, the pinned Stage0 V2 manifest, and its
single selected `stage0_cohort_source`. The selected cohort must be the complete
physical Silver cohort, with no direct-IUPHAR-ID source column. Preparation and
promotion check the frozen Silver table ID, version, file hashes and cohort,
reproduce the canonical rows from the pinned raw source and conversion ledger,
and preserve the Stage0 copies and proof artifacts with the migration backup.
These checks establish byte and business-row agreement, not an independent
attestation that the source was originally exported from that Delta table or
approval for production use.

### Execute independent reference acceptance

1. Obtain a publishable snapshot with admitted reviewed scope and an admitted,
   frozen Stage0 V2 cohort. Freeze a schema-version-2
   `bioetl_iuphar_reference_cases` document with
   reviewer/approval references, environment, full source selection, expected
   row count, snapshot digest, and independently reviewed per-case outcomes.
   Each case needs source references with verified byte hashes. Do not derive
   expected labels from the classifier output under test.
   Pin the cohort manifest, conversion-ledger index, normalization/rules/schema
   versions, and the complete selected cohort sources. Every selected source
   declares `bioetl_target_kernel_csv_v1` and `target_kind: protein`.
2. Declare every mandatory reference category before execution:
   `direct_type`, `direct_family`, `partial_direct`, `ambiguous`, `unmatched`,
   `identity_conflict`, `taxonomy_boundary`, `local_vs_direct`, and
   `non_applicable`. Each category has disposition `real_reference`,
   `engineering_only`, or `out_of_scope`, case IDs, a rationale, and independent
   hash-pinned source references. Out-of-scope categories have no case IDs.
   A family-only snapshot cannot qualify direct-type cases by inventing a
   target type; explicitly record that limitation.
3. Supply `scope_declaration` with `kind: bounded_reviewed_reference`, a scope
   ID, actual approval reference, limitations, reviewed and unreviewed row IDs.
   These disjoint sets must account for the full cohort. Real cases require
   expected `match_status`, `matched_target_id`, `iuphar_class`,
   `iuphar_annotation_status`, and `decision_status`, including explicit nulls
   where appropriate. `local_vs_direct` additionally requires `local_class`,
   `effective_class`, and `effective_source`; `non_applicable` additionally
   requires `input_validation_status`. The producer verifies that declared
   scenarios actually occur. Engineering-only cases do not inflate real
   reviewed coverage. Keep expected labels and proof bytes frozen before the
   run; do not generate them from its results.
4. Run the actual `chembl_target` pipeline in isolated `shadow` destinations
   using that same snapshot.
   Preserve its completed evidence manifest and successful run report. A
   standalone kernel invocation does not prove pipeline integration.
   For RF-006 release qualification, set the shadow profile rules to
   `local-rules-2026.12.16-rf006` and use its pinned SHA-256. This version
   uses the RF-005 computation. Keep the physical shadow table at `3.0.0`
   in fresh local destinations. The adapter computes the `3.7.0` projection
   for the evidence store. The shadow writer persists the legacy business fields.
   RF-004 and RF-005 candidate profiles support shadow execution only.
   The RF-006 release profile supports `enrich` on `3.7.0` after
   its own schema-2 acceptance receipt passes validation against the exact
   qualification profile, snapshot and Gold family registry.
   Build the release snapshot from the official acquisition and coverage review.
   The RF-003 species projection stays offline. Add individually approved
   species and accession anchors through the reviewed supplemental records.
   Preserve the source evidence for each such record and re-run RF-008 after
   any change to the profile, snapshot or reference bindings.
5. Run the following command after replacing every uppercase placeholder with
   an approved value. Choose a new output directory; acceptance does not
   overwrite an earlier occurrence.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.engineering.qa iuphar-target-acceptance `
  --profile 'PATH_TO_SHADOW_PROFILE_JSON' `
  --profile-sha256 'PROFILE_SHA256' `
  --stage0-manifest 'PATH_TO_STAGE0_MANIFEST' `
  --expected-labels 'PATH_TO_REVIEWED_REFERENCE_CASES_JSON' `
  --expected-labels-sha256 'REFERENCE_CASES_SHA256' `
  --pipeline-proof 'PATH_TO_COMPLETED_PIPELINE_EVIDENCE_MANIFEST' `
  --pipeline-report 'PATH_TO_SUCCESSFUL_PIPELINE_RUN_REPORT' `
  --run-id 'NEW_ACCEPTANCE_RUN_ID' `
  --run-started-at 'FROZEN_ISO8601_TIMESTAMP' `
  --output-dir 'NEW_ACCEPTANCE_OUTPUT_DIRECTORY'
```

The command checks the full admitted cohort, reviewed cases, evidence
integrity, frozen-provenance permutation determinism, execution bounds, and the
matching successful pipeline occurrence. Exit 0 and receipt status `PASS`
qualify only that supplied scope. Receipt V2 records the category matrix,
reviewed/unreviewed IDs, pinned versions, and
`scientific_status: bounded_reference_cases_only`;
`biological_accuracy_accepted` remains false.
`BLOCKED_INPUT` or `FAIL` is not admission.

Receipt `artifact_references` binds actual local file URIs and exact hashes
for the Stage0 manifest, cohort manifest, ledger index and copied evidence,
expected labels, matching pipeline proof/report, and all six kernel outputs.
The pipeline evidence manifest also binds the completed row-store artifacts.
Keep the dependency closure, not just the receipt JSON. The current pipeline
report producer does not expose effective-config or run-manifest immutable
URI/hash references; preserve those artifacts separately using their recorded
run identities, rather than inferring a path from `manifest_id`.

For an enrich profile, replace `acceptance: null` with the relative path and
SHA-256 of the accepted receipt. This creates new profile bytes and a new
profile digest. The dependency is noncircular: the receipt binds the snapshot;
the final profile binds the snapshot and receipt. Re-pin the final profile's
digest before building enriched candidates.

#### Independent reference for the reviewed V31 policy

The 2026-11-27 independent review froze GtoPdb 2026.3.1 at 3,390 source
records for 3,304 distinct IDs. The admitted scope contains 3,154 IDs and
9,057 species variants. The review records 150 exclusions and leaves
`allows_not_found` false. Official annotations retain precedence.

The only supplemental direct anchor is human UniProt `P35613` for existing
official target `3127` (`CHEMBL3580492`, family `852`,
`Other Protein Target`). The reviewer confirmed this mapping against both
legacy CSVs and the official release. For bovine `CHEMBL4471` (`P00735`),
the class `Enzyme.Hydrolase` has separate orthology and bovine EC evidence.
The human ortholog `P00734` supports the recorded relationship. The bovine
direct IUPHAR ID stays null.

The admitted register has 1,730 explicitly approved manual rows, including
21 approved cluster rows. The 728 diagnostic cluster proposals are excluded.
The preliminary `ZNF664` entry for `CHEMBL4105757` remains excluded. The
review verified the decisions and exact keys in the frozen Gold data.

The 1,000-row shadow cohort was selected from retained Bronze and includes
all 64 historical IUPHAR ID cases, the orthology case, and the supplemental
anchor. Source precedence, label definitions, and reviewed/unreviewed row
membership belong to the frozen independent reference. A separate byte-pinned
comparison verified the 107 shadow rows that used the manual fallback
against the approved identity keys, classes, and evidence references. All
107 had a null direct IUPHAR ID.

| Input or proof | SHA-256 |
| --- | --- |
| Raw official CSV | `9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb` |
| `_IUPHAR_target.csv` | `4756ff664c195aa5b54031d4403fe8eed8a144abfe9a6c3882978d1ec445b440` |
| `_IUPHAR_family.csv` | `3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3` |
| Reviewed scope | `b5b06e9679bf776dc3ae222ffa57df8661d11f31ab8baaf4c51e671f0a95fc6e` |
| Admitted reviewed inputs | `18ebd722d13b7bee3db3397d356d9f414276e917ec87a8ef8a2cfe37a3b5f6a1` |
| Independent evidence | `0e40ee4c6368b6555ebe8c35b3ed0e00ae1f3f3017c9daf9dc9a5ac5ce6fc516` |
| Stage0 V2 manifest | `2d877df31e6cd0ecd65efa323cd7d7ef2455fd3abc1d195dfaf9879172dd34f1` |
| Frozen expected labels | `9cb232b8d11084b2533ecf2215648a00e1cc5306f9cb615d3759c1a848720798` |
| Shadow profile | `abf6442c15d3311ae7570f97a7c915001f5ed77a6c9d082b22930ef43053d5b8` |
| Shadow proof | `61493626a053e0ad6c12e98a4f69d9b4636fe887c82a20c42a37a0b148c9089a` |
| Manual provenance comparison | `e153ab0c08db6fadda5886c4764edcc76ea6da323ead8fc7dad994cc25bce333` |
| Snapshot manifest | `2dcfde4b7790845383781b79e540b52ede0abf01def04a53cf952fd2c7bc0f1e` |
| RF-008 V2 receipt | `d4ce8e3ee3a4803d09902ce1658e2f0213100fcf546e57e5ef3bac953ba2b1da` |
| Enrich profile with the required receipt | `b02152d8cce606caa43915f9039c2275b99a098861e52acf47643a128640dd15` |

Shadow run `666e51a7-229f-5dca-9270-d835243301cb` completed on
`9c0aef926ad25a0c84fe48011829e413b4d24c2a`. RF-008 run
`429c4aed-51ff-42d6-af51-321a44f1fdd3` returned `PASS` on
`c9debf63adff9e0d62cb149189b1a1915822df00`. The producer verified
all 66 independent cases, including 64/64 historical IDs and their classes,
as well as evidence integrity, pipeline integration and deterministic output.
The final profile loaded with `require_acceptance=True`. The receipt records
`scientific_status: bounded_reference_cases_only` and
`biological_accuracy_accepted: false`. The separate
`proof-verification.json` records `ci.status: NOT_RUN` for this local execution.

The receipt and final profile are stored under
`reports/local/iuphar-13408-admission-20261127/rf008-429c4aed-51ff-42d6-af51-321a44f1fdd3/`
on the rehearsal host. Retain the referenced Stage0, labels, and shadow
artifacts at their pinned locations in the parent occurrence. This receipt
qualifies the profile for the complete V31 copy rehearsal.

### Prepare and promote complete physical tables

Build V31 Silver and Gold candidates at separate approved destinations from
the persisted complete old tables. The candidate builder does not refetch
provider records or run the ordinary limited pipeline. It preserves the
complete old target cohort independently in each layer, including Silver
targets removed from Gold by the final baseline reconciliation. A
`--limit 1000` smoke supplies no full-table migration proof.

Keep execution routing separate from deployment routing. An isolated shadow
execution uses its own configuration and empty destinations. The full
deployment entity YAML retains canonical sinks, filters, and business rules;
only its `pipeline.target_classification` section may change to the newly
pinned enrich profile. The migration loader resolves that YAML with the
actual configs root and settings and requires its destinations to equal the
canonical table paths. Candidate destinations come from the explicit plan.
Do not promote a YAML whose sinks point at temporary candidates.

Prepare a JSON migration plan outside the repository root. This example uses
placeholders deliberately; resolve the actual writer paths and replace them
before execution. Every path must be inside the existing approved workspace,
with no symlink/junction, nesting, overlap, or `.env` resource. The backup path
must not exist yet. Despite its name, `candidate_config` is the complete
**deployment** entity YAML to be promoted; `config` is the canonical entity
YAML. Neither file is the isolated shadow/build routing configuration.

```json
{
  "paths": {
    "workspace": "D:/github/BioactivityDataAcquisition",
    "silver": "ABSOLUTE_CANONICAL_TARGET_SILVER_PATH",
    "gold": "ABSOLUTE_CANONICAL_TARGET_GOLD_PATH",
    "assay": "ABSOLUTE_BASELINE_ASSAY_DELTA_PATH",
    "config": "D:/github/BioactivityDataAcquisition/configs/entities/chembl/target.yaml",
    "candidate_silver": "ABSOLUTE_CANDIDATE_TARGET_SILVER_PATH",
    "candidate_gold": "ABSOLUTE_CANDIDATE_TARGET_GOLD_PATH",
    "candidate_config": "ABSOLUTE_CANDIDATE_ENTITY_YAML_PATH",
    "backup": "ABSOLUTE_NEW_BACKUP_DIRECTORY"
  },
  "source_profile": "V30",
  "destination_profile": "V31",
  "legacy_include_fields": ["REPLACE_WITH_THE_COMPLETE_FROZEN_V30_INCLUDE_LIST"]
}
```

Copy the full explicit V30 `hash_policy.hash_policy.include_fields` list from the canonical
target entity configuration into `legacy_include_fields`. Keep it frozen
through preparation, promotion, and recovery. `source_profile` and
`destination_profile` are required. The executable pair is `V30` → `V31`
(contracts `3.0.0` → `3.1.0`). `V30`/`V31` → `V32` (contract `3.2.0`) is
declared and rejected until that field contract is installed; enrich mode does
not select it. Canonical `promote` also requires `"cutover_authority": "RF-013"`.
Copy rehearsal does not use that authority and does not switch the active tables.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration freeze-inputs `
  --plan 'PATH_TO_APPROVED_PLAN_JSON' `
  --output 'NEW_FROZEN_INPUT_MANIFEST_JSON' `
  --restoration-manifest 'PATH_TO_VALIDATED_FK_RESTORATION_MANIFEST'
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration build-candidates `
  --plan 'PATH_TO_APPROVED_PLAN_JSON' `
  --input-manifest 'PATH_TO_FROZEN_INPUT_MANIFEST_JSON' `
  --input-manifest-sha256 'FROZEN_INPUT_MANIFEST_SHA256' `
  --output 'NEW_CANDIDATE_EVIDENCE_DIRECTORY' `
  --run-id 'NEW_CANDIDATE_BUILD_RUN_ID' `
  --run-started-at 'FROZEN_ISO8601_TIMESTAMP'
```

`freeze-inputs` records table IDs, versions, physical file hashes, complete
Silver and Gold target IDs, assay facts, and original configuration digest.
When assay references targets absent from current Gold, pass the validated
`--restoration-manifest`. The same flag is required again on `prepare`.
`build-candidates` and `promote` reuse the frozen input and the prepare journal.
`build-candidates` requires those exact inputs still to exist. It classifies
every old Silver row with the admitted profile, computes V31 business hashes,
and uses the matching Silver projection for each old Gold target. Historical
Gold versions keep that current Silver projection when their saved business
fields would classify differently; validation compares those Gold rows with the
Silver projection. A relative `snapshot_manifest` is resolved from the approved
workspace, the same root used by the runtime loader and dependency collector.
It validates the full candidates and publishes a completed build manifest and
per-row classification evidence. Preserve the input manifest and build evidence.

#### RF-013 candidate validation on 2026-11-25

The isolated V30 → V31 candidate build processed every row in the frozen
shared target snapshot and added 37 verified targets referenced by assay Gold.
Silver grew from 1,000 to 1,037 rows and Gold from 922 to 959. The unchanged
assay Gold contained 983 rows and had zero unresolved target references
against the candidate. Readback confirmed the nine classification fields
and the admitted profile on every candidate row. The shared tables and
canonical configuration passed the before-and-after identity checks.

| Local evidence | SHA-256 |
| --- | --- |
| Frozen V30 inputs | `2f9ec88a5cf07279a2ad6c40e5b73063e4b496065273b3d75a66e0212436e22e` |
| Validated FK restoration | `c638ee9856c60ea1953ed66f4af3d4abc27f4d6b8a750850e99bf9c75f1fa1e7` |
| V31 candidate build | `c8e84e96ae265a63f0f37f407c8f8834fcfdf3b06647febfbf71cf22d078308d` |
| Classification evidence | `974a5682bd6563aed16ed5da434aefb3850d24ca4acccfac42e87f662ca5929e` |
| Admitted profile | `2d96b292124aa14aa47fa60c7bbdf2f5d04003a1998a8d004383e50a0c059aa3` |

Candidate run `845a0367-d099-46aa-a5a0-62df4e8cdfcc` supplies the inputs for the copy rehearsal.
Rehearsal and production deployment each need their own evidence.

Historical tables use the migration-only physical contract
`legacy_physical_target_v30_to_v31_v1`: candidates must contain exactly the old
physical columns plus the nine classification fields. Preserve every old value,
including technical metadata, except the recomputed `content_hash`. The validator
records known runtime metadata columns absent from the historical source rather
than inventing run provenance. For an absent nullable Gold `description`, only the
logical validation view supplies `None`; persisted columns remain unchanged.
Gold's existing four-column SCD envelope is validated separately, retaining its
datetime or ISO8601 text values. Present business and metadata fields and all nine
new fields remain validated. These bounded migration adaptations do not change
the schemas required for new runtime writes.

To refresh the policy on existing V31 tables, specify `source_profile: V31`
and `destination_profile: V31` in the plan. Freeze and validate both current
cohorts and their existing V31 hashes. Build each candidate from a complete copy
of its source table, appending one Delta commit that recalculates the
classification fields and content hashes for Silver and current Gold rows.
Closed Gold SCD versions retain their original values, and earlier Delta
versions remain readable. The refresh preserves the schema, target identities,
and foreign-key closure under physical contract
`existing_physical_target_v31_to_v31_v1`. Use a V31 `enrich` candidate config
bound to the new profile and its accepted RF-008 receipt. Gate the refresh with
`contour-report --require-ready` while the canonical tables stay `enrich`:
`READY` requires the live `enrich` mode and a candidate config separate from
the canonical one.

Before preparing a V31 refresh, verify the current writer configuration and
the stored profile independently:

1. Resolve the shared target configuration for standalone, workflow, and
   post-join composite writers. Record the config path, config SHA-256, mode,
   table contract, profile SHA-256, and destination paths. Record historically
   pinned workflow dependencies separately.
2. Read both target Delta tables and assay Gold. Record the Delta versions,
   distinct current target IDs, closed Gold rows, rows with no effective
   class, and orphan assay references. Compare the profile digest on every
   current target row with the final enrich profile envelope. Verify the RF-008
   receipt using the envelope's `acceptance` path and SHA-256 and the snapshot
   shared with the accepted shadow profile.
3. If the canonical configuration resolves to `off` while both tables are
   V31, pause target writers. On isolated copies, validate a separate
   `enrich` configuration pinned to the accepted profile already stored in
   the tables. Verify profile loading, non-destructive writer preflight,
   and the V31 guard for destructive workflow defaults using the copy
   verification procedure below. Obtain change
   authorization before restoring that binding on the shared contour.
4. Recheck the effective binding and current table digests after restoration.
   A standard `backfill` remains rejected for existing V31 tables. Keep the
   new profile in its own candidate configuration until the refresh reaches
   `READY`.

#### Verify the restored baseline binding on copies

Use the isolated config and Delta copies described below. Set the copied
`entities/chembl/target.yaml` to `enrich`, table contract `3.1.0`, and the
path and SHA-256 of the previously accepted profile. In `incremental-workflows/`
under the occurrence, copy the five workflow files from the copied `configs/`
tree and set their `workflow.defaults.run_options.run_type` to `incremental`. Use the
project Python from the checkout root. Save this snippet within the occurrence
and set its occurrence path before running it. It changes only the config
loader's root for the preflight calls and writes `restore-preflight.json`.

```python
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from bioetl.composition.bootstrap.assembly import storage
from bioetl.infrastructure.config.pipeline_config_api import load_pipeline_config_from_root
from bioetl.infrastructure.config.settings_api import Settings
from bioetl.infrastructure.config.workflow_config_api import load_workflow_config

occurrence = Path("reports/local/<occurrence>").resolve()
configs = occurrence / "configs"
settings = Settings(_env_file=None, test_mode=True, data_dir=occurrence / "data")
load_pipeline = partial(load_pipeline_config_from_root, configs_root=configs)
target = storage.hydrate_target_runtime_config(load_pipeline("chembl_target"))
profile = storage.load_target_runtime_profile(target, require_new_admission=True)
assert profile is not None and profile.acceptance_sha256 is not None
report = {
    "config_sha256": sha256((configs / "entities/chembl/target.yaml").read_bytes()).hexdigest(),
    "profile_sha256": profile.profile_sha256,
    "receipt_sha256": profile.acceptance_sha256,
    "workflows": {},
}
names = (
    "chembl_baseline", "chembl_core", "chembl_reference_pack", "chembl_target",
    "chembl_target_protein_classification",
)
with patch.object(storage, "load_pipeline_config", load_pipeline):
    for name in names:
        workflow = load_workflow_config(name, configs_root=configs)
        try:
            storage.preflight_workflow_target_dependencies(workflow, {}, settings=settings)
        except ValueError as exc:
            if "V31 target requires staged complete-cohort migration" not in str(exc):
                raise
        else:
            raise RuntimeError(f"{name} admitted a destructive run")
        incremental = load_workflow_config(name, config_dir=occurrence / "incremental-workflows")
        binding = storage.preflight_workflow_target_dependencies(incremental, {}, settings=settings)
        assert binding
        assert storage.preflight_workflow_target_dependencies(
            incremental, binding, settings=settings
        ) == binding
        report["workflows"][name] = {"incremental": "PASS", "backfill_guard": "PASS"}
with (occurrence / "restore-preflight.json").open("x", encoding="utf-8") as stream:
    json.dump(report, stream, indent=2)
print(json.dumps(report, indent=2))
```

On 2026-11-27 all five incremental preflights and their pinned replays passed.
All five backfill defaults were blocked by the V31 guard. The report is stored
at `reports/local/iuphar-13406-baseline-20261127/restore-preflight.json`.

| Verified byte identity | SHA-256 |
| --- | --- |
| Copied `enrich` target config | `8726685545fa80840b9b1db8a75447d658f028c5bf75b01fda4c054700a41a5b` |
| Final baseline profile | `2d96b292124aa14aa47fa60c7bbdf2f5d04003a1998a8d004383e50a0c059aa3` |
| Baseline RF-008 receipt | `64a3d6c22fb80630e188bb0bab240d0906b129f4f466a2ac31670374589df7c3` |
| Preflight report | `d906570024a9a1d1e0804ee8f5dfa1bbfb387330c96e7f4b927a71781786c625` |

Rehearse promotion and recovery against separate complete copies. The production
CLI binds the active configuration and canonical destinations; use the composition
API `bind_target_rehearsal` for a copy rehearsal. Keep `paths.workspace` at the
approved repository. Put every mutable plan resource, a complete copied configs
tree (excluding `.env*` and `*.env`), candidate tables, evidence, and a new backup
directory inside one dedicated `reports/local/<occurrence>` directory. The old
copied target configuration must match the active configuration byte for byte.
Pass explicit `Settings(_env_file=None, test_mode=True, data_dir=...)` with its
data directory inside that occurrence, then resolve the binding:

```python
binding = bind_target_rehearsal(
    paths,
    rehearsal_root=occurrence,
    configs_root=occurrence / "configs",
    settings=settings,
)
```

Supply that binding as `deployment` to input freezing, candidate construction,
preparation, promotion, and rollback. Keep the independently obtained binding for
recovery after a restart; do not reconstruct it from the journal being recovered.
The real profile loader, receipt admission, physical destination resolution,
validation, backup, and recovery remain active. Copy the complete
pinned dependency closure into the occurrence too, and update its references and
digests as necessary: rollback can restore those files, so preparation and recovery
refuse dependencies outside the rehearsal root. The candidate input manifest and
evidence output must also stay in that root. Migration resources may not overlap
active tables or configuration. Verify complete copied table/configuration byte
identity after rollback and unchanged canonical resources throughout the rehearsal.

For an isolated synthetic V33 occurrence, participating readers may hold
`read_synthetic_v33_rehearsal(paths, deployment=binding)` while reading all four
tables and the copied config. The context uses the migration lock and refuses
an interrupted or byte-inconsistent bundle until recovery completes. Do not move,
remove, or replace the shared `reports/local` lock root during the rehearsal.
To load the old classification profile after rollback without depending on its
original location, use `read_synthetic_v33_old_profile(paths, deployment=binding)`
from `bioetl.infrastructure.storage.target_synthetic_rehearsal_binding` and
perform the read inside that context. It remaps the original profile reference
in memory to the checked, restored closure and leaves the old YAML unchanged.
It refuses the promoted configuration; it does not by itself replay the rest of
the pipeline or verify that nonparticipating readers are stopped.
The lock does not fence readers or writers that ignore it, qualify the synthetic
profile, or authorize a live cutover; those remain separate requirements.

A completed synthetic V33 promote/rollback may publish a rehearsal receipt via
`python -m scripts.ops target-classification-rehearsal-receipt write|verify --spec
<path> --receipt <path>` (module entry
`python -m scripts.ops.target_classification_rehearsal_receipt` is equivalent).
The receipt binds code digests, the four restored table versions, the actual
rollback journal, the synthetic runtime profile, and the archived EX-013 seal
generation under
`configs/reference/iuphar/extended-v1/seal-generations/<profile_sha256>/`
(`profile.json`, `acceptance.json`, `meta.json`). The seal is provenance for
scope `ex013-self-qual-seed-v1` only: `biological_accuracy_accepted` stays
false and the receipt remains `synthetic_not_admitted`. It does not admit live
V33 (`assert_live_promotion_allowed` still refuses `3.3.0`) and does not
authorize EX-015 cutover.

#### RF-013 promotion and rollback rehearsal on 2026-11-25

The rehearsal promoted full copies of the frozen V30 inputs and the validated
V31 candidate from the preceding build. Physical readback measured 1,037
Silver rows, 959 Gold rows, and zero unresolved target references from the
983 assay Gold rows. Every target row carried the admitted profile.

The native rollback resumed after a Windows file-sharing error while replacing
the journal and reached `rolled_back`. The restored target Silver, target Gold,
and configuration matched the original bytes. Assay Gold stayed in place and
its file digests matched before and after. Original backups and displaced V31
copies were retained. The shared configuration and tables matched their
pre-rehearsal bytes throughout.

| Local evidence | SHA-256 |
| --- | --- |
| Rehearsal summary | `7fd62157baf13fdde0b67fcb53966ad1972e789eebf6831b86fb30079a2ae298` |
| Final rollback journal | `7b61b4e8f6bc0999a7084da13d6593abc18d4de7e0750e0f80fa17d02aed95bf` |
| `contour-report --require-ready` result | `fe8377e164e612fa509d9ed496f7171b71a90591e53404bfa85b852f99baa9b8` |

The contour returned `READY` with the canonical mode still `off`. It admitted
the bounded RF-008 receipt and recorded live readback as `NOT_RUN`.
The rehearsal report used the passing PR Gate for the candidate build at
`b682ec32bc86c4c960c30a9731ef6b77ac6a174f` (PR #13389). Refresh the CI
attestation with the accepted rehearsal PR head before cutover.

Before the real `prepare`, stop and quiesce every canonical writer and hold the maintenance
window through backup, promotion, verification, or rollback. A stable freeze
does not itself prevent a later writer. Do not start preparation while a
pipeline or reconciliation transform can still mutate these resources.

To preserve an offline EX-005 candidate alongside the migration backup, pass
`--offline-candidate PATH --offline-candidate-sha256 SHA256` to `prepare`.
The pair pins and backs up its typed dependency closure; it does not activate
the candidate or grant admission to live enrich. Both arguments are required
together, and the candidate must remain inside the approved workspace.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration prepare `
  --plan 'PATH_TO_APPROVED_PLAN_JSON' `
  --restoration-manifest 'PATH_TO_VALIDATED_FK_RESTORATION_MANIFEST'
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration promote --plan 'PATH_TO_APPROVED_PLAN_JSON'
```

For a V31 policy refresh (`source_profile: V31`, `destination_profile: V31`),
run `prepare` without `--restoration-manifest`. `validate_target_candidate`
requires contract 3.1.0 and unchanged cohorts for a refresh plan and rejects
any restoration manifest.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration prepare `
  --plan 'PATH_TO_APPROVED_V31_REFRESH_PLAN_JSON'
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration promote --plan 'PATH_TO_APPROVED_V31_REFRESH_PLAN_JSON'
```

`prepare` validates admission, strict V31 schemas, unique target IDs, unchanged
legacy business values and identities, V30/V31 hash recomputation, the complete original target
cohort separately in each layer, and inclusion of the non-null final baseline
assay target IDs in Gold. Gold may contain additional preserved target IDs;
Silver can retain targets removed from Gold
by the workflow's final reconciliation. Gold's
`description` alias is mapped back to Silver's `target_description` for the
legacy hash check. Every candidate Silver row is classified again against the
admitted snapshot; its nine new fields and the corresponding Gold projection
must agree with that result. For a V31 refresh, this projection check covers
current Gold rows. The validator compares closed Gold rows with their originals.
Preparation copies and hashes the entire physical old tables and configuration,
then writes `journal.json`.

`promote` rechecks canonical, candidate, and assay bytes and validation before
moving both candidates and the configuration into place. It journals each
move, retains originals, and restores already moved pairs on an activation
error. Keep the maintenance window open through verification.

#### RF-013 shared-table cutover on 2026-11-25

The local shared `chembl.target` Silver and Gold tables and their active
entity configuration were cut over at 11:47 UTC. The active mode is
`enrich`, with effective table contract 3.1.0 and profile
`2d96b292124aa14aa47fa60c7bbdf2f5d04003a1998a8d004383e50a0c059aa3`.
Both target tables were read back at Delta version 0. Silver had 1,037 rows,
Gold had 959 rows, and there were zero unresolved target references from the
983 unchanged assay Gold rows. The original V30 target tables and entity
configuration were verified in the backup. This occurrence uses a local
pinned dependency and deployment configuration.

| Local evidence | SHA-256 |
| --- | --- |
| Cutover summary | `69b51fa5cdfe1bcca6d3da42db2163d1c6a78fb0e2bd3166108a7628f1b3f279` |
| Promotion journal | `e912c12b637e443cc2d04f4f663d634adfcd519b85a827ed9aa869b3b4810b8b` |
| Ready evidence for PR #13390 at `bec891d8ce017ee8001e854320eccb3d245ff537` | `e7199b77e379f4a3fb520c3c9189c0ab7ad273e72cb6f489d05b982758d3c38e` |

For a post-cutover workflow on these tables, select `--run-type incremental`
explicitly. The checked-in workflow default selects backfill. Record the
post-cutover run and readback evidence before claiming `LIVE_ACCEPTED`.

### Record main-contour acceptance

Shadow, the isolated `--limit 1000` enrich, composite enrich, migration, and
live readback are separate statuses. A passing smoke does not prove the full
cohort. `biological_accuracy_accepted` stays false for a bounded RF-008
reference; a matched count must not be recorded as biological qualification.
For V30 → V31, keep ordinary writers paused and use the frozen V30 source
configuration until `promotion_decision` is `READY`. For V31 → V31, verify that the canonical
configuration resolves to `enrich` with the accepted profile stored in the
current rows and use a separate candidate configuration. After `READY`,
`promote` runs in a window with no writers. `LIVE_ACCEPTED`
requires that promotion plus a readback of the next ordinary run. If a gate
fails after promotion, the command exits 1 with `rollback_required: true`;
restore with the rollback command above. Do not switch the mode to `"off"`
instead of restoring the tables.

Write the evidence JSON outside the committed tree. Point the command at the
actual discrepancy report, independent expectations, shadow business table,
shadow classification artifact, enrich table, repeat table, XLSX, isolated
Silver/Gold, main-contour Silver/Gold, and assay inputs. `--shadow-table` is
the unchanged V30 business cohort. `--shadow-classification` supplies the
status distributions; the business table does not. `--table`,
`--isolated-silver`, and `--isolated-gold` are the `--limit 1000` enrich
cohort. `--silver` and `--gold` are only the later main-contour readback. The
command recomputes hashes, status distributions, XLSX round-trip, historical
columns, current assay FK closure, and the canonical config digest. A file is
identified by its byte SHA-256. A Delta directory is identified by the SHA-256
of its current business-field projection, and a pinned hash is not accepted
when that identity was not measured. Every current enrich, Silver, and Gold
row must carry the claimed `target_class_profile_sha256`; a digest that is
only well formed does not confirm the classifier that wrote the rows. Current
rows of `--silver` and `--gold` are checked against
`migration.effective_profile_sha256`. Those live observations stay separate
from the isolated `--limit 1000` profile values. Current
rows are those with a missing or true `_is_current`. A CSV cell `False`,
`false`, or `0` is closed before that check. Closed versions do not close an
assay FK. Live readback compares each current Gold target with the current
Silver row of the same id. Two current rows of one id fail that readback.
Both rows must contain every classification field; a missing field is not a
null match. The comparison does not use the `--limit 1000` smoke table, and
the smoke hashes are not taken from the main-contour tables. A standard XLSX that carries
`_bioetl_export_manifest` is restored before the historical-column check, so
text split across cells is joined. The command does not promote, edit
configuration, or replace an existing report path.

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration contour-report `
  --evidence 'PATH_TO_CONTOUR_EVIDENCE_JSON' `
  --discrepancy-report 'PATH_TO_DISCREPANCY_REPORT' `
  --expectations 'PATH_TO_INDEPENDENT_EXPECTATIONS' `
  --shadow-table 'PATH_TO_SHADOW_BUSINESS_TABLE' `
  --shadow-classification 'PATH_TO_SHADOW_CLASSIFICATION_TABLE' `
  --table 'PATH_TO_ENRICH_TABLE' `
  --repeat-table 'PATH_TO_REPEAT_ENRICH_TABLE' `
  --xlsx 'PATH_TO_STANDARD_XLSX' `
  --isolated-silver 'PATH_TO_ISOLATED_SILVER' `
  --isolated-gold 'PATH_TO_ISOLATED_GOLD' `
  --silver 'PATH_TO_MAIN_SILVER' `
  --gold 'PATH_TO_MAIN_GOLD' `
  --assay 'PATH_TO_ASSAY_TABLE' `
  --output 'NEW_CONTOUR_REPORT_JSON' `
  --require-ready
```

On Linux or WSL, use the prepared interpreter from the repository root. The
evidence document uses `schema_version`
`bioetl_iuphar_main_contour_evidence_v1`. Every key below is required; a
not-run phase still uses these objects. `local` and `ci` stay `NOT_RUN` until
their own evidence hash or 40-character commit SHA is supplied. Composite
acceptance stays `BLOCKED` while the composite Gold contract omits the nine
classification fields, even when both column groups already list them. Keep
the report with the occurrence; do not commit it.

```json
{
  "schema_version": "bioetl_iuphar_main_contour_evidence_v1",
  "shadow": {
    "executed": false,
    "run_id": null,
    "separate_directory": false,
    "contract_version": null,
    "business_rows_unchanged": false,
    "profile_sha256": null,
    "config_sha256": null,
    "cohort_sha256": null,
    "discrepancy_report_sha256": null,
    "independent_expectations_sha256": null,
    "row_count": 0,
    "status_counts": {
      "iuphar_match_status": {},
      "local_class": {},
      "effective_class": {},
      "decision_status": {}
    },
    "source_completeness": "not_recorded"
  },
  "isolated_enrich": {
    "executed": false,
    "separate_directory": false,
    "limit": null,
    "full_table_proof": false,
    "silver_contract": null,
    "gold_contract": null,
    "profile_sha256": null,
    "config_sha256": null,
    "evidence_manifest_sha256": null,
    "persisted_silver_sha256": null,
    "persisted_gold_sha256": null,
    "repeat": {
      "same_inputs": false,
      "same_versions": false,
      "classification_sha256": null,
      "repeat_classification_sha256": null
    },
    "xlsx": {
      "table_sha256": null,
      "xlsx_sha256": null,
      "historical_columns": []
    }
  },
  "composite_enrich": {
    "executed": false,
    "separate_directory": false,
    "agreed_cohort_sha256": null,
    "same_cohort_as_shadow": false,
    "classification_columns_present": false
  },
  "migration": {
    "rehearsal_rollback": "NOT_RUN",
    "fk_unresolved": null,
    "writers_quiesced": false,
    "promoted": false,
    "source_identity_matches": false,
    "effective_config_sha256": null,
    "effective_profile_sha256": null,
    "physical_contract": null,
    "backup_retained": false,
    "full_cohort": false
  },
  "live": {
    "readback": false,
    "next_run_executed": false,
    "next_run_id": null,
    "tables_match_promoted": false,
    "classification_reproduced": false,
    "observed_profile_sha256": null,
    "observed_config_sha256": null
  },
  "biological": {
    "biological_accuracy_accepted": false,
    "matched_count": null,
    "matched_count_used_as_qualification": false,
    "scientific_status": null,
    "rf008_receipt_status": "NOT_RUN",
    "rf008_receipt_sha256": null,
    "independent_reference_sha256": null,
    "reviewer_reference": null
  },
  "local": {"status": "NOT_RUN", "evidence_sha256": null},
  "ci": {"status": "NOT_RUN", "commit_sha": null}
}
```

## Verification

- Confirm the selected configuration, contract version, actual schema hash,
  normalization identity, and profile digest in the effective configuration
  and [run manifest](run-manifest-inspection.md).
- Read `classification-verification.json`, `m-parity-report.json`, and
  `proof-verification.json` separately. A `PASS` in one file does not change
  the status stored in the others. `ci.status: NOT_RUN` means CI was not
  recorded for that head. Do not relabel it as `PASS`.
- Keep `biological_accuracy_accepted: false` until a reviewed biological
  receipt says otherwise. Engineering checks, M comparison, and pipeline proof
  do not grant that receipt.
- For shadow, verify unchanged V30 rows/hash scope plus complete separate
  evidence. For enrich, verify V31 on both tables, coherent profile values,
  completed evidence, full cohort preservation, and baseline FK closure.
- Read `contour-report` phases and axes separately: `local`, `ci`,
  `migration`, and `biological`. `promotion_decision` is not a biological
  accuracy claim, and `matched_count` does not change
  `biological_accuracy_accepted`.
- Inspect all executed receipt checks, category dispositions, bounded scope,
  source digests, output hashes,
  and matching successful integration report. Retain unresolved disagreements
  for owner review; a green software test is not reference-case approval.
- For replay, retain the exact profile, snapshot, payload, receipt, effective
  configuration, and run/workflow dependency artifacts. Replay pins their
  recorded identities and rejects changed bytes; it must not resolve a
  `latest` alias or substitute a newly available snapshot. Workflow resume
  retains the stored target configuration/dependency rather than taking the
  current default.

### RF-013 live acceptance on 2026-11-25

The shared `chembl_target` workflow completed at 12:34 UTC using fresh ChEMBL
input. It ran in `incremental` mode with `--no-cached-bronze` and the per-run
`--required-persistence-profile degraded_observable`. The first invocation
exited during configuration validation because the default `replay_ready`
requires an immutable Bronze snapshot. The final run retained its workflow,
pipeline, and classification manifests.

- Workflow run `d2fb7a28-e29e-5d4e-a2ff-c0cd2f904ad3`
- Pipeline run `4d8b54c7-763f-5598-abd5-bf48ddf7567c`
- 11,055 Bronze records, 365 Silver quarantines and 1,572 Gold exclusions
  under the active contract.
- 10,690 current Silver rows at Delta version 23 and 9,118 current Gold rows
  at Delta version 11. Each of the 10,690 stored Silver classifications
  matched its run evidence. All nine fields agreed between current Gold and
  Silver for every current Gold key.
- Zero unresolved target references from the 983 assay Gold rows. All
  promoted target identities are still present in their respective layers.

`contour-report --require-ready` returned `LIVE_ACCEPTED`. The active
local deployment is `enrich` on 3.1.0. This operational acceptance
uses the bounded RF-008 receipt and carries the accepted cutover PR
#13392 CI at `35befda97a6857fe479c5e1caff94a1d0ec848e0`.

The local deployment workspace retains the acceptance files under
`reports/local/iuphar-v31-rf013-live-20261125-v2/`. For a repeat report, use
`live-evidence.json`, `live-measurement-paths.json`, and
`--repo-root` pointing to `contour-source-bindings/` in that directory.
The pipeline report is under `reports/run-reports/pipeline/chembl_target/`
and the classification manifest under
`data/output/control/target_classification/`, each in the pipeline run ID
directory.

| Local evidence | SHA-256 |
| --- | --- |
| Live contour | `4df2caca933bc81eca0372df344f8cd0241e1553dc2f4d5fe79729b2bf94776c` |
| Live evidence | `4c20b88de2987d7304d0e682c7f4ead849913f8a3cda2e2e8772c7f9eee8dfc4` |
| Live measurements | `6eb75566770e8e9c17947fe3256509981998b33891e5118f907f2273733f664d` |
| Pipeline report | `f002e1fe9f3cbb6c5d213550b528336cc33511299f5d7359910ef287a51d305d` |
| Classification manifest | `e7a8c0c2e0b37ca1b20d05995840922e69faa4611c96da93c397967ab712e339` |

### RF-013 V31 refresh on 2026-11-27

The shared `chembl.target` tables were refreshed from V31 to V31 in the
authorised 17:00–18:30 window (UTC+03:00). The pre-promotion contour returned
`READY` with local and CI checks passing and a retained backup.
`LIVE_ACCEPTED` was recorded at 17:46:41 local time
(14:46:41 UTC).

- Code deployed at `627d517dc1d71ff92919ca57396b3df74dedc6da`.
- Rehearsal PR #13438 passed its gate at `dc37df9273b6dabd2b3dfae9fdba587578ddf06a`.
- Active mode `enrich`, contract `3.1.0`, and policy
  `hgnc-uniprot-reviewed-target-class-v1`.
- Enrich profile SHA-256 `b02152d8cce606caa43915f9039c2275b99a098861e52acf47643a128640dd15`.
- Effective local configuration SHA-256 `e4de770dd608a9ba45b213416dc931044e07d82349458a812248cc63bdeab469`.
- The controlled incremental `29f2fb28-eb43-579a-b367-5fbe531d43f7` used one
  hash-pinned Bronze record. The stored projection agreed between Silver and
  current Gold across all nine classification fields.

| Layer | Delta version after incremental | Current rows | No effective class |
| --- | ---: | ---: | ---: |
| Silver | 25 | 10,690 | 1,117 |
| Gold | 12 | 9,118 | 768 |

Both layers retained the original business cohort and previous Delta versions.
The 64 historical reference IDs and their classes, 37 closed Gold versions,
and 983 assay Gold rows were preserved. Unresolved assay target references
numbered zero. The two XLSX files contain the current rows at the accepted
Delta versions and passed round-trip verification. The journal and original
bundle are retained under `backup/`. The migration lock was released and the
active configuration admitted subsequent incremental writes.

At the time of this refresh, V31 was applied as a deployment-local override.
The checked-in `configs/entities/chembl/target.yaml` now selects the admitted
V31 profile by default. Before resuming jobs on the migrated Silver and Gold
tables, verify that every writer uses the active V31 configuration and the
admitted profile digest listed above.

The deployment host retains the evidence and exports in
`reports/local/iuphar-13410-rf013-20261127-1700/`.

| Path relative to the cutover directory | SHA-256 |
| --- | --- |
| `frozen.json` | `1d45834ce3cb0c79653628acaf0f06d0da8f1f70a275059c9787fcf3d18f9bce` |
| `build/build-manifest.json` | `f5d58b026c74909344d4e0188653474cfc197e19c64507421ba7e45b34a075ba` |
| `ready-contour.json` | `ac317e3cfc64b28c348cba84d7df1bd11a8bfe023f78f44034d5f10d6a934149` |
| `backup/journal.json` | `61ab44a8536acdd9de3a15d4189f8f67e05d7304503749488a524602b8466cf6` |
| `live-contour.json` | `383b0c931fb2eee6a7c74fb8539c2df7bfdca4ff414fbf0a2edfa7e8918317d1` |
| `incremental-readback.json` | `10c9edba3b4d93a349197a3c02751ab69c988ffd71143bc36a6a689313047c38` |
| `writer-release-verification.json` | `328ab6e96ba3fc07ac1e317bf19d9bf9be04d9397161ef1feae3635af53305e8` |
| `xlsx/verification.json` | `71e6b3803b943edd863e1321f60d50eb56740d0a0ae246dce6f34ec6ad565846` |
| `xlsx/chembl-target-silver-v31.xlsx` | `2b42f795c9aa33647824ebd75ae3a89ea14552eeb72045e2eb46def35b83a228` |
| `xlsx/chembl-target-gold-v31.xlsx` | `2491b28e91b77dd81dff09b906a026f0380c925aa4e5bb4eb3cb2402396e1111` |

## Compliance

Use the admitted profile for ordinary writers. A new profile requires reviewed
inputs and the promotion procedure. Use one contract for shared-table writers, preserve
historical and recovery artifacts, and keep local inference separate from
direct IUPHAR evidence. Software contract fixtures cannot waive acceptance.

## Rollback

Keep all writers quiescent and use the same approved plan:

```powershell
.\.venv-win\Scripts\python.exe -m scripts.ops target-classification-migration rollback --plan 'PATH_TO_APPROVED_PLAN_JSON'
```

Rollback restores both physical original tables and their original
configuration, preserving displaced candidates in the backup directory. It
verifies original bytes, journals each restored pair, and can retry a partial
restore only while those original bytes still match. Switching the mode to
`"off"` alone is insufficient. A Delta-version-only restore does not remove
the enriched physical schema. Do not clear the tables, delete backups, or
weaken the compatibility guard to bypass recovery.

## Post-incident

Record the original and final configuration digests, all writer identities,
profile/snapshot/receipt digests, run IDs, migration journal, full-cohort and FK
checks, and any recovery action. Preserve earlier reports and reference
decisions. Promote production only after actual inputs and all required
acceptance evidence are available and reviewed.

## Source owners

- Profile and snapshot admission: `src/bioetl/infrastructure/adapters/iuphar/snapshot_loader.py`
- Official snapshot builder: `src/bioetl/infrastructure/adapters/iuphar/snapshot_payload.py`
- Canonical cohort exporter: `src/bioetl/infrastructure/adapters/iuphar/cohort_projection.py`
- Stage0 V2 roles and immutable copies: `src/iuphar_target_class/stage0/v2.py`
- Bounded reference coverage contract: `src/iuphar_target_class/reference_coverage.py`
- Workflow/runtime dependency binding: `src/bioetl/composition/bootstrap/runtime/publication_vocab_init.py`
- Schema and hash profile selection: `src/bioetl/infrastructure/config/target_classification_profile.py`
- Evidence publication: `src/bioetl/infrastructure/adapters/iuphar/evidence_store.py`
- Acceptance implementation: `src/iuphar_target_class/integration_acceptance.py`
- Acceptance CLI: `scripts/engineering/qa/iuphar_target_acceptance.py`
- Physical migration and journal: `src/bioetl/infrastructure/storage/target_classification_migration.py`
- Full persisted-cohort candidate builder: `src/bioetl/infrastructure/storage/target_candidates.py`
- Deployment configuration binding: `src/bioetl/composition/bootstrap/runtime/composite_runtime_management_bundle.py`
- Physical migration CLI: `scripts/ops/target_classification_migration.py`

## Audit remediation 2026-11-23

`iuphar_*`, `local_*` and `effective_*` keep separate roles. `target_type` remains the ChEMBL value. `source_unavailable` is not the same status as `not_found`. Standalone classification sees identifiers only. Full UniProt and protein features become available after composite dependency joins. The composite target runtime binds its post-join stage in classification modes other than off. An explicitly attached classifier remains available for callers that do not bind that stage.

Primary accessions come from `component_accessions`. `target_xref_uniprot_ids` are auxiliary and do not enter the required exact channel. Unknown auxiliary accessions stay diagnostic. A component accession does not prove a complex.

Connected local rules use catalog version `iuphar-local-rules-20261123`. EC 7 is Translocase under Enzyme. It is not Transporter. The pinned snapshot capability remains `family_only`. Paths are stored root to leaf. A `family_only` snapshot is not upgraded to full annotation.

Table contract `3.2.0` adds nullable detail columns to the nine V31 fields. Arrays are canonical JSON text. Null means the value was not computed. Default enrich stays on `3.1.0`. `off` and `shadow` cannot select `3.1.0` or `3.2.0`. The production entity configuration pins `enrich` and table contract `3.1.0`.

Standard XLSX export splits long text across the original data column and additional columns such as `<column>__bioetl_part_0002`. The `_bioetl_export_manifest` sheet records the part columns and source schema. Restore uses the manifest to reassemble the source columns.

Assay to target closure reports the missing target ids. A placeholder or a row without `source_sha256` is refused. `contract_mismatch` stays a blocker until `contract_decision` is `resolved`. The 37 missing Gold targets are not invented.

Offline candidate construction and validation support table contract `3.2.0`. The live target migration driver currently rejects `3.2.0` promotion. The audit evidence for promotion requires successful rehearsal rollback, FK closure, explicit biological acceptance and live-promotion authorization. Shadow is available. Enrich stays on an isolated catalog. A missing CI SHA is `NOT_RUN`. Class-match counts, including the diagnostic 633 and 374 figures, are not biological accuracy. No IUPHAR API key is required for the offline classifier.

## Check the saved ledger source evidence

Use the read-only check before citing the source-evidence report:

```bash
python -m scripts.engineering.qa.iuphar_ledger_report --check
```

The check ties the saved report to the reviewed CSV records. It does not
adjudicate biological classification or qualify the extended release.

## Read the prepared subclass contracts

Standalone physical 3.4.0 and Composite Gold 1.4.0 add a working target subclass, an optional subgroup, a decision status and source evidence. Use the explicit versions on qualification copies. Read the field list from the selected physical schema before decoding records. A historical version can omit the field. In a version that declares it, a null official array means the row was not evaluated, and an empty JSON array means the row was evaluated without confirmed official membership.

Read `iuphar_subclasses`, `iuphar_family_ids` and `iuphar_family_paths` for provider membership. The working decision uses `target_working_subclass`, `target_subgroup`, `target_subclass_status` and `target_subclass_evidence`. The evidence records the selected ChEMBL target, GtoPdb identifier, taxon, entity and component scope, release, profile digest, rule version and reason. Direct family type can establish an official subclass for a family-only snapshot. For channel families, the subclass records the provider branch. Ligand dependence or a gating mechanism requires independent evidence.

Open exported XLSX with the supported evidence workbook reader. Read the canonical JSON arrays and evidence objects from TSV and CSV after decoding the table format. Compare every declared column by target ID with Delta. A change to the working profile or table version requires separate release approval.

### Repeat the historical standalone V31 to V34 rehearsal

Use a dedicated `reports/local/<occurrence>` tree containing copied V31
Silver and Gold target tables, the matching assay Gold table and the historical
entity configuration. Keep the copied configs and data under that occurrence
and stop its writers before freezing the inputs. The source YAML is the exact
Git blob at `5b0159d6730217d0474545d996d26210447e97ec:configs/entities/chembl/target.yaml`.
Preserve its line endings when extracting it and verify both source pins.

| Source artifact | Required SHA-256 |
| --- | --- |
| V31 target YAML | `caef823532c33732aac24350bca0feb3762df0e69bd37c1e9adb348785c3b83d` |
| `configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json` | `769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716` |

Set the plan's `source_profile` to `V31` and `destination_profile` to
`V34`. Use the historical YAML's full `hash_policy.hash_policy.include_fields`
as `legacy_include_fields`. Bind all four source resources and allocate
disjoint candidate and backup paths within the occurrence. The candidate YAML
declares `enrich` and table contract `3.4.0`, with changes limited to
`target_classification`. Point the candidate at the profile copy inside that
occurrence with a repository-relative path. Keep its runtime dependency closure
inside the occurrence and verify it against the profile digest.

Run the following actions with `python -m scripts.ops.target_classification_migration`.
Supply `--plan`, `--rehearsal-root`, `--rehearsal-configs` and
`--rehearsal-data` each time.

1. Run `rehearsal-freeze-inputs` with `--output` for a fresh input manifest.
2. Run `rehearsal-build-candidates` with `--input-manifest`,
   `--input-manifest-sha256`, `--output` for a fresh build directory,
   `--run-id` and `--run-started-at` with an explicit time zone.
3. Run `rehearsal-cycle` with both input manifest options and
   `--standalone-manifest` pointing to `build-manifest.json` in that build
   directory, plus `--standalone-manifest-sha256`. Expect the same Silver and
   Gold table IDs at the next Delta version during promotion and their original
   versions after rollback. Verify that the restored target YAML and unchanged
   assay files match the input manifest.
4. After an interrupted promotion, preserve the backup and journal and run
   `rehearsal-recover` with the same plan and occurrence options. Recheck the
   original versions and file hashes. Repeat the command against the
   `rolled_back` journal to verify the restored occurrence again. Preparation
   and recovery both require the same pinned historical V31 source bytes.
   Verify that an interrupted occurrence and its journal match that pin before
   restoring either table.

This procedure qualifies an isolated standalone copy. Live V34 admission remains
deferred under [the historical V34 decision](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/13929#issuecomment-7509136826).

### Complete effective subclasses

Standalone 3.7.0 and Composite Gold 1.7.0 require one canonical JSON label in
`effective_subclasses` for each `Enzyme` and `Transporter`. The accompanying
`effective_subclass_projection_version` identifies the rule at the storage boundary.
Projection `1.1.0` writes the parent class and subclass separately. A legacy
`Enzyme.Hydrolase` decision with a confirmed EC group becomes `Enzyme` with
`["Hydrolase"]`. The projector derives the subclass from scoped evidence and uses
`Unresolved enzyme subclass` when the evidence is insufficient. It assigns
`["Nuclear receptor"]` to `Receptor` targets with confirmed provider membership.
An unsupported legacy nuclear-receptor selection receives `requires_review`.
Rebuild `1.0.0` tables in fresh destinations before switching writers to `1.1.0`.
The `effective_subclass` object in `target_subclass_evidence` records the decision
kind, reason, reviewed source references, component role and subgroup when available.
Provider family paths and the independent EC observation retain their original scope.

For an Enzyme, a label describes a confirmed EC group, a reviewed reaction set or
a verified component role. The reviewed component must match the target identifier,
taxon, primary component and accession. The joined UniProt EC observation is
bound only when its accession, target and component agree with the ChEMBL scope
and both sources establish the same taxon. Integral representations such as
`9606` and `"9606.0"` identify the same taxon. Missing or conflicting taxa leave
that UniProt observation unbound. For a Transporter, the label describes the
family group even when the optional family path is missing. A verified regulatory or accessory component role is recorded
in evidence. The `Unresolved enzyme subclass` and `Unresolved transporter subclass`
labels retain rows where the available evidence supports no specific decision.
Count these separately from confirmed subclass coverage.

For each qualification, create a fresh attempt directory and copy the reviewed
configuration and frozen Bronze inputs into it. In both copies set
`pipeline.target_classification.mode: enrich` and
`pipeline.target_classification.table_contract: "3.7.0"` in
`configs/entities/chembl/target.yaml`. Keep the profile and digest pinned. In the
Composite copy set `composite.gold_contract_version: "1.7.0"` in
`configs/composites/target.yaml` and include the dependency Bronze. Pass the actual
Bronze partition date for each copy.

```bash
python -m scripts.ops qualify-target-subclasses workflow --attempt-root /absolute/checkout/reports/local/target-standalone-v37 --bronze-date YYYY-MM-DD
python -m scripts.ops qualify-target-subclasses composite --attempt-root /absolute/checkout/reports/local/target-composite-v170 --bronze-date YYYY-MM-DD
```

For 3.7.0 the command processes the entire selected Bronze cache. Check both
chosen contracts, the target key set, reviewed cases, unresolved counts and
the final Gold XLSX against its Delta version.
The project configuration selects the new contracts for ordinary writes. Existing
tables on an earlier contract fail preflight before any write. Build the new pair
in a fresh output root and verify it before changing the operational data root.
To roll back, restore the previous config and its corresponding Silver and Gold
destinations together.

### V37 fresh-root matrix and cutover rehearsal (audit v8 / #14011)

Instruction version `1.1.0`. This section fixes Phase 0 п.1 for the V30…V37
matrix and the fresh-root cutover rehearsal used before operational admission
in #14025. Phase 0 п.6 recovery routes for Composite 1.7 remain owned by
#14024; rehearse them with that recovery journal, not by editing paths by hand.

| Path | Mode |
| --- | --- |
| `V30→V31`, `V31→V31` | Executable pairs of the acting migrator |
| `V31→V33`, `V32→V33` | Synthetic or explicit isolated rehearsal |
| `V31→V34` | Isolated historical rehearsal only (#14012) |
| Transition onto acting V37 | Fresh-root qualification of both pairs, including marker `1.0.0→1.1.0`. In-place migrator stays deferred |

Audit v8 changed qualification parameters relative to the earlier V36-focused
contour: qualify the current Target contracts `3.7.0` / `1.7.0`, attest the
fresh-root transition with marker `1.1.0`, keep V36 isolation, and record
rehearsal Go/No-Go separately from the live cutover in #14025. XLSX readback
must name the selected Delta version, including `0`.

Print the machine matrix and Phase 0 decisions:

```bash
python -m scripts.ops target-v37-fresh-root matrix
```

Capture a read-only baseline of the four current destinations (standalone and
Composite Silver/Gold), including configuration digest, Delta ID and version,
and `effective_subclass_projection_version`:

```bash
python -m scripts.ops target-v37-fresh-root baseline \
  --release-id RELEASE_ID \
  --config-root /absolute/legacy/configs \
  --data-root /absolute/legacy/data \
  --output /absolute/checkout/reports/local/v37-baseline/legacy.json
```

Build and verify the candidate pairs with `qualify-target-subclasses` in fresh
`reports/local` roots (separate attempt roots for standalone and Composite).
Assemble one candidate data root that contains both qualified Silver/Gold pairs
under `output/{silver,gold}/{chembl,composite}/target`, with a matching
candidate config root whose contracts are `3.7.0` / `1.7.0`. Capture the
combined candidate with `baseline --candidate` under the same release ID.
Compare its Delta IDs and versions with the qualification readback, and retain
the resulting JSON outside both config and data roots. The candidate check
resolves the effective contracts and verifies the configured IUPHAR profile
digest. The Composite DQ and shared-policy files must resolve to files within
the hashed candidate config root. Keep four independent legacy tables and the
corresponding config available for rollback. Place the occurrence directory
outside both configuration roots.

Versioned cutover rehearsal under one occurrence (writers stopped, config
switch, both table pairs, interrupt, rollback without manual edits):

```bash
python -m scripts.ops target-v37-fresh-root begin-cutover \
  --occurrence-root /absolute/checkout/reports/local/v37-cutover \
  --release-id RELEASE_ID \
  --legacy-config-root /absolute/legacy/configs \
  --legacy-data-root /absolute/legacy/data \
  --candidate-config-root /absolute/candidate/configs \
  --candidate-data-root /absolute/candidate/data \
  --candidate-baseline /absolute/checkout/reports/local/v37-baseline/candidate.json
python -m scripts.ops target-v37-fresh-root stop-writers --occurrence-root /absolute/checkout/reports/local/v37-cutover
python -m scripts.ops target-v37-fresh-root switch-config --occurrence-root /absolute/checkout/reports/local/v37-cutover
python -m scripts.ops target-v37-fresh-root interrupt --occurrence-root /absolute/checkout/reports/local/v37-cutover --after switching_config
python -m scripts.ops target-v37-fresh-root rollback --occurrence-root /absolute/checkout/reports/local/v37-cutover
```

After a clean rollback drill, start a **new** occurrence with `begin-cutover`
(a journal in `rolled_back` cannot resume `stop-writers` in the same root).
Stop the writers separately, then record the result with `stop-writers`. The
first successful call captures the final legacy rollback baseline, including
transactions committed after the rehearsal began. Repeating `stop-writers`
preserves that baseline. Publication checks it again and refuses to switch if
the legacy configuration or tables changed after the recorded stop.
`switch-config` stages the change in the journal. `switch-tables` compares
the config and Delta identities to the saved candidate baseline, then publishes
both roots together in the rehearsal's `active-deployment.json`. Repeat
`switch-tables` after an interruption in `switching_tables`. Compare the XLSX
to the active candidate Delta versions. Rollback rechecks the saved legacy
baseline before restoring both bindings. For a version-1 journal, rollback
checks the four recorded Delta snapshots without hashing the configuration
tree. Keep those versions and their files available in Delta history. The
restored binding opens the latest legacy tables and preserves writes committed
since the rehearsal began. Start from a new baseline for a forward
switch. Real readers and writers, deployment pointers and operator Go are
verified separately in #14025.


### Паспорт квалификации V37 и решение о переключении

На 10 декабря 2026 года конфигурация проекта выбирает `enrich`, профиль
`2026.3.1/profile-gold-family-v3.1.json`, standalone `3.7.0` и Composite
Gold `1.7.0`. Обе записи используют маркер проекции `1.1.0`. Временный
допуск #14009 связывает профиль, acceptance и snapshot по SHA-256 до
активации EX-014/EX-015. Роли файлов и статусы исторических контрактов
описаны в реестре. Поправка опубликованного V31 вынесена в проверяемый
erratum. [Допуск](../../../configs/reference/iuphar/operational-admission.json) ·
[Контракты и поправка V31](../../04-reference/contracts/README.md).

| Назначение | Строки | Enzyme / unresolved | Transporter / unresolved | Проверенных колонок XLSX |
| --- | ---: | ---: | ---: | ---: |
| ChEMBL Silver | 1 000 | 491 / 1 | 32 / 2 | 63 |
| ChEMBL Gold | 922 | 434 / 1 | 32 / 2 | 63 |
| Composite Silver | 1 000 | 491 / 1 | 32 / 2 | 180 |
| Composite Gold | 1 000 | 491 / 1 | 32 / 2 | 66 |

В изолированной репетиции все четыре таблицы прошли сверку на Delta v0.
Каждая из 1 000 мишеней присутствовала в обоих Silver, а штатный фильтр
исключил из ChEMBL Gold 64 unicellular и 14 acellular. Все четыре XLSX
сошлись с экспортированными значениями Delta. Complete replay Composite
подтвердил совпадение Silver и Gold. По 25 Nuclear receptor в каждой
таблице имеют `effective_class=Receptor`, `iuphar_class=Receptor`,
`iuphar_match_status=matched`, `target_subclass_status=official` и
`target_working_subclass=Nuclear hormone receptors`. [Отчёт квалификации](../../../reports/evidence/14011/qualification.md) ·
[Протокол readback](../../../reports/evidence/14011/readback-receipt.json).

Реестр покрывает 22 курируемых решения, из них 21 со статусом `VERIFIED`.
Для `CHEMBL3313` происхождение решения имеет статус `UNVERIFIED`, при этом
в квалификации мишень получила рабочую метку SLC. Учитывайте этот статус в
операторской приёмке отдельно от заполненности `effective_subclasses`.
[Реестр источников](../../../configs/reference/iuphar/v37-subclass-review-provenance.json).

Историческая матрица драйвера разрешает `V30 → V31` и `V31 → V31`.
Пары `V31 → V33` и `V32 → V33` используются для synthetic или isolated
rehearsal. Переход `V31 → V34` разрешён в изолированном корне с историческим
V31 YAML, закреплённым по SHA-256. V36 и 1.6.0 имеют собственные физические
назначения. Для повторного использования таких путей требуется физический
откат. Переход на V37 выполняется в свежем корне. [Историческая репетиция](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14012).

### RF-113 dual write admission and rollback protocol (#14628)

Instruction version `1.1.0` of the fresh-root cutover plus the active
`operational-admission.json`. Laboratory GO for both write pipelines does **not**
authorize production cutover. Keep production roots and the live admission
unchanged until the owner issues a separate cutover decision.

Before any laboratory write rehearsal:

1. Load the pinned profile with `require_acceptance=True`.
2. Call `validate_target_write_admission` independently for `chembl_target` and
   for `composite_target` (`composite=("composite/target","composite/target")`,
   `composite_contract="1.7.0"`). Success of one pipeline never admits the other.
3. Capture candidate `release_pins` (profile, acceptance, snapshot, rules,
   matching policy, classification schema, normalization, gold-family registry,
   contracts `3.7.0` / `1.7.0`) via `baseline --candidate`.
4. Apply the #14024 first-failure rule inside the four-table check: a Composite
   Silver without a confirmed Gold pair is `NO-GO`; preserve the original root
   and retry from a new isolated root.

Print the dual-admission matrix (positives and foreign-destination negatives):

```bash
python -m scripts.ops target-v37-fresh-root admission-matrix \
  --config-root /absolute/checkout/configs \
  --admission /absolute/checkout/configs/reference/iuphar/operational-admission.json \
  --profile /absolute/checkout/configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json \
  --profile-sha256 769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716 \
  --output /absolute/checkout/reports/local/rf113/admission-matrix.json
```

Run two disjoint recovery rehearsals under new occurrence roots (never resume a
`rolled_back` journal):

1. `begin-cutover` → `stop-writers` → `switch-config` →
   `interrupt --after switching_config` → `rollback`, then re-capture the legacy
   baseline and require four-table readback equality (`path_sha256`,
   `key_set_sha256`, Delta id/version/schema, marker, `config_sha256`).
2. New occurrence: `begin-cutover` → `stop-writers` → `switch-config` →
   `switch-tables` → `rollback`, then the same four-table readback.

Pointer interrupts (RF-113 audit control): reproduce four crashes in
`switching_tables` and `rolling_back`, immediately before and immediately after
publishing `active-deployment.json`. Record the journal phase and
`read_active_binding` roots. Ordinary writes stay blocked until the journal and
active roots agree (`require_cutover_writes_aligned`). After restart, retry the
interrupted operation idempotently, finish `switch-tables` → `active` and
`rollback` → `rolled_back`, then re-read the four restored tables against the
legacy baseline hashes and key sets. Production cutover stays `NOT_ENABLED`.

Evidence pack for the 2026-12-18 laboratory rehearsal:
[qualification](../../../reports/evidence/14628/qualification.md) ·
[admission matrix](../../../reports/evidence/14628/admission-matrix.json) ·
[interrupt recovery](../../../reports/evidence/14628/recovery-interrupt-switching_config.json) ·
[switch-tables recovery](../../../reports/evidence/14628/recovery-switch-tables-rollback.json) ·
[pointer interrupts](../../../reports/evidence/14628/recovery-pointer-interrupts.json) ·
[owner decision draft](../../../reports/evidence/14628/owner-decision-draft.json).

Laboratory result on that pack: both admissions `GO`, both recoveries
`readback_equal=true`, production cutover `NOT_ENABLED` / overall readiness
`NO-GO` until #14624, #14627, #14636 and the owner cutover decision land.

Статус операционного cutover по протоколу #14011 — **`NOT_RUN`**. Для
отдельного запуска #14025 применяйте следующий порядок.

1. Получить протокол Go, окно обслуживания, ответственного и утверждённые
   upstream/downstream зависимости. Записать все четыре прежних и четыре
   целевых назначения, их Delta ID и версии, снимок принятого конфига,
   SHA-256 профиля, acceptance и snapshot. Отдельно записать решение по
   `CHEMBL3313`. Подтвердить доступность точки возврата и проверок клиентов.
2. Снять read-only baseline всех назначений и остановить писателей обеих
   пар. Подготовить свежие Silver и Gold для ChEMBL и Composite. До
   переключения прочитать четыре таблицы, проверить контракты, маркер,
   ключи, evidence и XLSX, привязанные к фактически прочитанным версиям.
3. Под одним идентификатором выпуска переключить конфигурацию и все четыре
   назначения. Повторить readback и убедиться, что читатели используют
   согласованные версии. До подтверждения удерживать запись остановленной.
4. При нарушении критериев возвратить прежнюю конфигурацию и все четыре
   указателя. Повторить readback прежних Delta ID, версий, схем и ключей,
   после чего возобновить запись. Если прервана запись одной пары Composite,
   применять описанную ниже процедуру восстановления. Сохранить фактический
   результат `completed`, `rolled_back` или `deferred` в #14025.

У аудита latest-экспорта номер фактически прочитанной Delta-версии входит
в идентичность v2. Запрос явной версии, включая 0, сохраняет существующую
идентичность. Для CSV legacy-ветки сохраняют тип строковых идентификаторов
и ведущие нули. [Политика экспорта](../../security/export-policy.md) ·
[Фактическое переключение](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14025).

### Реестр результатов аудита V37

| Находка | Результат к 10 декабря 2026 |
| --- | --- |
| F-01 | #14011 подтвердил fresh-root и изолированный возврат. #14012 закрепил историческую V34. Общий in-place переход отложен. |
| F-02 | #14009 закрепил временный SHA-допуск и независимую квалификацию EX-013. |
| F-03 | #14010 привязал 22 решения к реестру источников и выделил один `UNVERIFIED`. |
| F-04 | #14014 — единственный владелец. Проверены привязка EC к таксону и компоненту и обработка пропусков. |
| F-05 | #14014 сохранил границы EC-компонента и вида. Подтверждение Nuclear receptor закреплено в контракте #14002. |
| F-06 | `viewer/default` скрывает `iuphar_type_raw`. Полный разрешённый экспорт проверен в #14011. Правки широкой политики доступа отложены. |
| F-07 | #14016 разграничил сборку сессии. #14017 записал владельцев общих проекций V34–V37. |
| F-08 | #14012 проверил журнал и откат исторической V34 по закреплённым исходным байтам. |
| F-09 | #14018 зафиксировал карту платформ, тест замены журнала, CRLF и Linux `renameat2` / `dir_fd`. |
| F-10 | #14019 связывает этот runbook, квалификацию и операционный шаг. |
| F-11 | #14013 подтвердил матрицу реестра и поправку V31. Смена nullability исторических схем отложена. |
| F-12 | #14015 убрал дублирование владения полями. Порядок 186 Silver и 66 Gold полей проверен на физических таблицах. |
| F-13 | #14006 — аудит явной версии. #14023 — идентичность фактически прочитанного latest. #14007 — legacy CSV и raw IPC. |
| F-14 | #14008 закрепил проверку manifest и `abandon_attempt()` с проверками повтора. |
| F-15 | `deferred`. Требуется отдельный критерий для сохранённого `table_contract` и старых путей политики. |
| F-16 | `deferred`. Различие UniProt accession и изоформы сохраняется, выбор из конкурирующих источников provenance требует отдельной проверки. |
| F-17 | #14014 подтвердил эквивалентность `9606.0` и `9606`. Остальные EC-токены и сложные типы отложены. |
| F-18 | #14016 и #14017 закрепили сборку и владение проекциями. Изменение необязательных операций evidence отложено. |
| F-19 | #14015 закрепил `effective_subclass_projection_version` в `FIELD_LAYER_BY_NAME`. Остальные вопросы `rule_bundle_version` отложены. |
| F-20 | #14005 закрыл guard V1.7. #14024 закрепил восстановление пары, явный historical replay и наличие соседнего `target.yaml`. |
| F-21 | `deferred`. Влияние порядка конфликтов на конечный хеш требует сквозного теста. |
| F-22 | #14018 опубликовал измеренное покрытие, рабочие ветки и ограничения платформ. |
| F-23 | `NOT_PROVEN` для происхождения номера находки. |
| F-24 | `NOT_PROVEN` для происхождения номера находки. Самостоятельное provenance-решение закрыто в #14010. |
| F-25 | `NOT_PROVEN` для происхождения номера находки. |
| F-26 | `NOT_PROVEN` для происхождения номера находки. Операционный результат остаётся в отдельно разрешаемом #14025. |

[Задачи и критерии аудита #14019](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14019) ·
[Платформенное покрытие #14018](../../../reports/evidence/14018/coverage.md).

### Recover an interrupted Composite Target 1.7 pair

Use the original attempt's run ID, attempt ID, evidence root, and accepted
profile SHA-256. Confirm the expected Silver and Gold destinations before
running the [recovery command](../../../scripts/ops/target_classification_migration.py)
from the checkout that owns the active contract.

```bash
python -m scripts.ops recover-composite-target-pair \
  --silver-path "$SILVER_TARGET" --gold-path "$GOLD_TARGET" \
  --evidence-root "$TARGET_EVIDENCE" --recovery-root "$RECOVERY_JOURNAL" \
  --profile "$IUPHAR_PROFILE" --profile-sha256 "$IUPHAR_PROFILE_SHA256" \
  --run-id "$RUN_ID" --attempt-id "$ATTEMPT_ID"
```

If both tables had a previously confirmed pair, the command checks their
previous seal identity under the merged write lock. It restores the interrupted
Silver to the confirmed data version, checks the unchanged Gold version,
refreshes existing Silver CSV exports and their raw sidecars, and records the
outcome in the recovery journal. Verify both reported Delta versions and read
back the expected keys before resuming writes. If the Gold version changes
between attempts, reconcile the pair before trying again. If both commits for
the interrupted run already landed, use the verified evidence recovery path.

If no confirmed pair exists and only the first Silver was written, keep the
partial Silver, its exports and the original evidence for diagnosis. Allocate
a new isolated root with both destinations empty and use a new run ID. The
original root stays blocked by the destination guard. Keep historical
quarantine journals and their files for manual reconciliation.

Historical replay without a classification stage requires explicit Composite
Gold 1.1.0 and Target 3.0.0 pins with classification mode `off`. A Composite
Gold 1.7.0 configuration requires `entities/chembl/target.yaml` in its own
configuration root.

### Reproduce the historical 3.6.0 and 1.6.0 qualification

The full projection uses standalone `3.6.0` and Composite Gold `1.6.0`.
Use a new absolute directory under the checkout's `reports/local` for each
workflow or Composite attempt. Copy the full `configs` tree into the attempt.
In that copy, set `pipeline.target_classification.table_contract` to `3.6.0`
and keep `mode: enrich` with the reviewed profile and its pinned digest. For
Composite also set `composite.gold_contract_version` to `1.6.0` and
`composite.target_ec_policy` to `validated_activity_v1` in
`configs/composites/target.yaml`. Any reviewed enzyme source documents belong
in the attempt's `reviewed-enzyme-sources` directory.

Place the frozen Bronze inputs in `data/output/bronze` inside the attempt
and verify them against the input manifest. Supply the partition date of the
frozen inputs and include the dependency Bronze for Composite.

```bash
python -m scripts.ops qualify-target-subclasses workflow --attempt-root /absolute/checkout/reports/local/target-standalone --bronze-date YYYY-MM-DD
python -m scripts.ops qualify-target-subclasses composite --attempt-root /absolute/checkout/reports/local/target-composite --bronze-date YYYY-MM-DD
```

The command binds the exact Silver and Gold paths, runs against cached Bronze
with a 1,000-target limit, and writes local reports under `run-reports`. Each
attempt is single-use. Export `chembl.target` and `composite.target` with
`bioetl export --layer silver|gold --format xlsx --table-version <version>`
using the corresponding attempt's `BIOETL_DATA_DIR` and `BIOETL_CONFIGS_ROOT`.
Supply `--manifest-generated-at <timestamp>` for both tables. Add
`--profile full` only for `chembl.target` and read its workbook from `full/`.
For a full-fidelity qualification export of authorized copies, specify
`--requester <id> --role exporter --redaction-profile none`. The default role can omit raw
provider fields such as `iuphar_type_raw`.
Read the produced workbooks back and compare them with the declared Delta
versions by ChEMBL target ID. Use `target_working_subclass` and
`target_subgroup` for filtering and retain the official labels, family paths,
decision status, evidence and EC fields in the export. For an `Enzyme`, the
`effective_subclasses` array contains the confirmed EC-derived working label
or an empty array when the decision abstains.

Working-subclass rule `enzyme-ec-subclasses-1.2.0` publishes a clean mix of
reconciled EC classes on one bound single-protein component as `Enzyme` and
`Multifunctional`. Category 7 counts in a mixture. This case carries reason
`multiple_confirmed_ec_subclasses` without form evidence. The reviewed UMPS
form keeps `same_protein_reviewed_form` and hashed evidence. Other forms of
that target keep an empty working subclass for a multiple-group decision.

The standalone `3.6.0` and Composite `1.6.0` writer pair seals this decision
with marker `2.2.0`. Use strategy B on a fresh storage root for existing
`2.1.0` markers. Preserve the original Silver and Gold roots and their
exports. Rebuild the candidate pair and verify the new marker and the
working subclass on readback before changing the consumer destination.

On a separate copy, simulate writing the candidate Silver while Gold still
points at the baseline. Restore the original Silver version and check its table schema. Delta Restore
can restore the data files while retaining newer classification columns. If
that occurs, rewrite only the isolated Silver copy with the original schema
and rows, keeping the Delta history. Read both tables and their exports again. Record table IDs, versions, schemas, key
counts, content hashes and available historical versions in the receipt.
Release approval, including GPCR subgroup qualification, remains a separate
decision.

### Independent family candidates

For candidate qualification, classify the target batch with its pinned profile and retain the
`BatchResult` and the corresponding `IndexedSnapshot`. Supply independently curated assertions
as a JSON object with `version` set to `1.0.0` and an `assertions` array. Each assertion binds
`target_id`, `taxon`, `accession`, `component_id`, `family_id`, `graph_release`, `level`
(`family` or `ancestor`), `rule_version`, `source`, `source_release` and `evidence`.

Read the frozen document with `parse_family_assertions(content, expected_sha256=...)` from
`iuphar_target_class.family_candidates`. Pass the returned tuple to
`iuphar_target_class.pipeline_io.publish_family_candidate_companion` together with the batch,
snapshot, approved output root and a fresh destination. The function returns the SHA-256 of
the companion. An empty assertion array permits direct official results and records abstentions.
Inspect `status`, `level`, evidence and competing assignments before qualifying candidate rules.
This procedure is opt-in and writes a separate qualification artifact.

### Target projection 1.2 qualification

The candidate contract pair is standalone `4.0.0` and Composite `2.0.0`.
Keep the active rollout on `3.7.0` and `1.7.0` pending the evidence described
in [ADR-065](../../02-architecture/decisions/ADR-065-target-effective-subclass-projection.md).
The qualification command accepts both modes below. Use separate attempts with
an absolute root under the checkout, a copied config tree, and the same cached
Bronze input cohort. For Target 4.0.0, create a fresh attempt directory under `reports/local`
for each run. Before copying the Bronze inputs, prepare the candidate configs
in each empty directory with the following command (use an absolute path).

```powershell
python -m scripts.ops target-classification-migration prepare-v4-config --attempt-root $candidateWorkflowRoot
python -m scripts.ops target-classification-migration prepare-v4-config --attempt-root $candidateCompositeRoot
```

The command reads `configs/reference/iuphar/candidate-v4/qualification-v1.json`,
checks the existing 2026.3.1 profile against the qualification admission, and
sets the contract pair to 4.0.0 and 2.0.0 only in the new copy. It refuses an
existing configs directory. It does not change operational admission, start a
run or grant production approval. Keep the input manifest and its authorization
with the attempt.

```powershell
python -m scripts.ops target-classification-migration qualify-subclasses workflow --attempt-root $candidateWorkflowRoot --bronze-date $bronzeDate
python -m scripts.ops target-classification-migration qualify-subclasses composite --attempt-root $candidateCompositeRoot --bronze-date $bronzeDate
```

The Composite qualification requires cached Bronze for the selected dependencies
as well as the seed. Capture the actual Delta versions when exporting each
table with `bioetl export`. Compare the old and new outputs by target ID and
source cohort. Record every changed label, its scope and the rule that produced
it. Check the four IUPHAR scalar columns through their independently
qualified extended profile.

## Gold v13 для исследования подклассов ChEMBL Target

**17 декабря 2026 года.** Для расширения `effective_subclasses` используйте
исследовательский снимок Gold v13 на профиле `v37-offline-005`.
[Сводка квалификации](../../../reports/evidence/target-gold-v13/qualification.json)
фиксирует идентификаторы таблиц, контрольные суммы и границы проверки.
[Инструкция по сборке](../../../configs/reference/iuphar/v37-offline-005/README.md)
воспроизводит профиль. Для проверки покрытия нужна также исходная таблица.

Перед сравнением сверьте Delta ID и версию с разделом `baseline` сводки.
Отберите актуальные строки и проверьте уникальность `target_id` и `entity_id`.
У каждой такой строки `target_class_profile_sha256` должен совпадать
с `baseline.profile_sha256` из сводки. У копий одной Delta-таблицы могут
совпадать ID, версия и набор мишеней при разных профилях классификации.
Для сверки состава отсортируйте `target_id` по возрастанию, добавьте LF после
каждого идентификатора, включая последний, и вычислите SHA-256 байтов UTF-8.
В новом изолированном запуске те же решения записаны в другую таблицу Gold
версии 11. Номер версии имеет смысл только вместе с Delta ID.

| Шаг проверки | Мишени |
| --- | ---: |
| Bronze ChEMBL 37 | 11 055 |
| Silver после карантина 341 записи | 10 714 |
| После фильтра Gold по `organism_class` | 9 143 |
| После фильтра длины `component_accessions` | 9 142 |

У `CHEMBL3390824` три accession, поэтому последний фильтр исключает эту
строку. Для каждой следующей итерации сохраняйте все 9 142 ключа Gold.
Сравнивайте решения с v13 и последней принятой итерацией по каждому ключу.

## RF-211. Многомерная таксономия ADR-068

Срез #14658 фиксирует оси ADR-068 и не меняет Gold или Silver. Инвентарь полей, примеры и статус сравнения лежат в [rf211-taxonomy-inventory.json](../../../reports/evidence/target-gold-v13/rf211-taxonomy-inventory.json) и [rf211-taxonomy-inventory.md](../../../reports/evidence/target-gold-v13/rf211-taxonomy-inventory.md).

Родители остаются Enzyme, Receptor, Ion Channel, Transporter и Other Protein Target. Семь признаков плана: семейство, подсемейство, молекулярная функция, каталитический статус, роль компонента, механизм активации и контекст. Контекст делится на биологический процесс, локализацию и условия наблюдения. Подсемейство остаётся дочерней меткой семейства. Неизвестный каталитический статус отличается от пустого списка EC. В ADR-068 1.2.0 исторический `target_subgroup` остаётся необязательным и сохраняет прежнее значение. Роль задаёт отдельная логическая ссылка `component_role_ref` на проверенную запись для этой мишени, компонента и формы. Без подходящей записи роль неизвестна. Новых физических столбцов нет.

Проверка без записи:

```bash
python -m iuphar_target_class.rf211_taxonomy_inventory --check
```

Версионируемый отчёт строится по файлам репозитория. Локальные копии таблиц на его содержимое не влияют. Для отдельной проверки укажите путь к корню таблицы Gold через `--check --gold-delta <путь>`. Команда открывает версию 13, сверяет Delta ID, профиль, актуальность и состав 9 142 мишеней. Она не проверяет эквивалентность всех значений новой модели. Итог сравнения в отчёте остаётся `BLOCKED`. Перечень осей и типов связей передаётся в #14659 и #14660.

Класс заполнен у 9 099 мишеней, ещё у 43 он отсутствует. Конкретный подкласс
есть у 5 525 мишеней (60,44%). Засчитывайте строку один раз, если список
содержит хотя бы одну непустую метку помимо `Other protein targets` и меток
с префиксом `Unresolved`. Поле `target_subgroup` опционально. В очереди
3 617 мишеней, включая 2 867 пустых списков, 478 нерешённых случаев
и 272 общие метки. Для 90% нужны ещё 2 703 конкретных назначения.

### Границы допуска этого профиля

**Производственное решение — NO-GO.** В изолированном запуске совпали
решения по всем 32 полям классификации после учёта смены SHA-256 профиля
в `target_class_profile_sha256` и `target_subclass_evidence`.
RF-008 прошёл в пределах 22 независимых примеров частичной прямой
аннотации. Отдельно совпали 90 утверждённых классов в Silver и 70 из них
в Gold. Проверка Composite охватывает отдельные 1 000 мишеней.

Ни одна из 685 новых классификаций относительно исходной Gold v11 не
входит в эти 112 контрольных строк. Область всех 685 решений ограничена исследованием
(`AI review / offline qualification only`). У 72 сохраняется статус
`requires_review`. До выпуска проверьте их независимо и разберите отличия от рабочего профиля,
включая утрату конкретных подклассов у `CHEMBL2364674` и `CHEMBL2364679`
из-за недостаточно точного таксона. В отдельной проверке 22 согласованных
предложений по подклассам выявлено девять расхождений на уровне класса.
Только одно из них, `CHEMBL3708161`, входит в расширение на 685 мишеней.

На тех же ключах Gold кандидат заполнил 690 пропусков относительно рабочего
профиля и изменил 31 ранее заполненный класс. Все 31 замены совпали с
утверждёнными решениями RF-006 и уже присутствовали в исходной Gold v11.

Оба процесса записи отклонили кандидата при проверке рабочего допуска.
Сводка не предоставляет права записи. После изменения профиля или эталонов
повторите RF-008 и физическую проверку. Перед переключением проверьте
допуск обоих процессов по правилам выше.

### Проверка предложений с известными подклассами (RF-001a, #14520)

В каталоге `reports/evidence/target-gold-v13/` сохранены реестр
`rf001a-review.csv` и сводка `rf001a-review.json`. Сначала сверьте SHA-256
байтов CSV с `ledger_sha256` и состав ID по правилу LF выше. В исходном
пакете отбор по `already_used_under_parent = True` даёт 100 уникальных
однокомпонентных мишеней и восемь пар класса и подкласса. Пара должна
встречаться в Gold v13 под тем же родителем. Это проверка словаря.
Научное заключение и исключения указаны для каждой мишени отдельно.

| Итог AI review | ID | Как использовать |
|---|---:|---|
| `SUPPORTED` | 54 | Проверить допуск индивидуального решения на основании функции и идентичности белка. |
| `FAMILY_ONLY` | 32 | Поддержано только семейство. Не переносить активность, специфичность или свойства изоформы. |
| `CHECK_PROJECTION` | 13 | Проверить переход из `target_working_subclass` в `effective_subclasses` у 12 многофункциональных ферментов и CHEMBL3041. Не дублировать правила. |
| `REQUIRES_HUMAN_REVIEW` | 1 | Для CHEMBL5280 уточнить идентичность формы из ChEMBL при расхождении названия и функции архивного белка. |

В 20 из 32 ортологических пар FUNCTION ссылается на выбранного донора.
Это одно свидетельство. При разных идентификаторах Ensembl сверяйте
конкретный белок, таксон и accession по обеим записям. Для CHEMBL5032
донор имеет локальную метку SLC. Проверяйте собственное семейство Q9GJT6.

Поле `prior_user_proposal` сохраняет исходные согласования CHEMBL4105913
и CHEMBL5280. Новых человеческих заключений нет. В отдельных случаях
доступна только аннотация публикации. Результаты ограничены указанными
утверждениями. Реестр не загружается в профиль и не меняет покрытие Gold.

### Семейства Other Protein Target (RF-001b, #14521)

В том же каталоге `rf001b-review.json` связывает по SHA-256 реестр
`rf001b-review.csv` и проект словаря `rf001b-vocabulary.csv`. Отберите
`already_used_under_parent = False` и `parent = Other Protein Target` в
`review-sheet.csv`. Проверьте 380 уникальных ID, таксон, компонент, форму
и accession по Gold v13 и UniProtKB 2026_04. Пересечений с RF-001a и
остальными 3 137 ID нет.

Сначала проверьте происхождение семейства. Для каждой из 124 прямых связей
нужны точный токен accession в видовом поле `targets_and_families.csv`,
совпадение мишени и конечного узла, а также путь от 864 в Gold и
`gtopdb_2026_3_1.py`. Эти 44 узла подтверждают членство. Официальная
метка всех 124 строк остаётся общей. Для 114 из 124 мишеней ключ семейства
присутствует во вспомогательном каталоге `_IUPHAR_family.csv`.
Сверка конкретных связей в `_IUPHAR_target.csv` даёт 110 совпадений,
11 отсутствующих связей и три расхождения по AHR (971 и 1121).
Сохраните оба источника. Не подменяйте путь или официальный статус.

| Итог независимой AI-проверки | ID | Условие применения |
|---|---:|---|
| `MEMBERSHIP_ONLY` | 108 | Для локального L2 требуется решение о проекции конечного узла при сохранении официальной метки. |
| `LOCAL_PROPOSAL` | 249 | Доказательства относятся к конкретной форме и не создают прямого соответствия IUPHAR. |
| `CHECK_PROJECTION` | 6 | Проверить допуск имеющейся рабочей метки. |
| `HOLD_CATALOG`, `HOLD_CONFLICT` | 14 | Сначала разобрать отсутствующие связи и разногласия по AHR. |
| `HOLD_CATEGORY` | 2 | Отложить решение о группе 949 для VSIR. |
| `HOLD_ROLE` | 1 | Для ANXA9 проверить встречную аннотацию GO:0015464. |

Из 59 входных названий 49 совпадают с названиями узлов GtoPdb 2026.3.1.
Совпадение имени не доказывает членство. В проекте словаря для семи
локальных циклинов и двух CCNB1 предложено общее имя `Cyclins`.
Исходное `Cyclins (CCN)` и узел 1131 сохраняются у двух прямых совпадений.
Не применяйте правило по префиксу CCN. После объединения остаётся 58 имён,
из которых 57 предложены к согласованию и одно отложено.

Согласование словаря, подтверждение назначения и производственный допуск
учитывайте раздельно. Не используйте реестр в качестве рабочего профиля.
В `other_protein_groups.py` проверка ограничена таксоном 9606 и
исключает официальный статус семейства. Не обходите эти условия подменой
таксона или статуса. Для новых условий требуется отдельная квалификация.

### RF-004b. Локальные семейства в отдельном профиле L2B

Профиль `v37-offline-l2b` предназначен для изолированной проверки ChEMBL
Target 3.7.0. Рабочего допуска нет. Словарь #14521 определяет допустимые
названия. Правило `reviewed_other_protein_family_v1` проверяет также
индивидуальное предложение владельца и соответствие области AI review
по `rf001b-review.csv`. Дополнительная независимая AI review относится
только к принадлежности к семейству. Новых утверждений человеком нет.

| Мишень | Таксон и компонент | Основание и границы применения |
| --- | --- | --- |
| CHEMBL1250349 | 9031, P01109, 5176 | Полноразмерный MYC, IPR050433 и IPR011598. Исключить Myc-nick. |
| CHEMBL2311237 | 10090, P63158, 7223 | Hmgb1, GeneID 15289. После разделения P07155 использовать только мышиный P63158. |
| CHEMBL4630804 | 10090, O70305, 19419 | Atxn2, IPR045117. Отрицательная аннотация GO:0050692 ограничивает конкретное взаимодействие. |
| CHEMBL4680035 | 10090, Q62296, 19627 | TEF-3 соответствует Tead4, GeneID 21679. P70282 является вторичным идентификатором. |
| CHEMBL5045 | 10116, Q6P6Q7, 3356 | TrEMBL, GeneID 25124 и IPR001217 согласуются на уровне STAT. Активность изоформы не выводится. В описании компонента нет конечной цифры 1. |

Правило требует исходного решения `resolved` для Other Protein Target,
единственного кода `source_unavailable`, полного совпадения формы и
отсутствия рабочего или официального подкласса. Назначение остаётся в
`effective_subclasses` с основанием в `target_subclass_evidence`.
Класс, рабочий статус, группа и поля IUPHAR сохраняются. В частности,
шесть рабочих меток из RF-001b сами по себе не дают конкретный L2.
Из 255 предложений RF-002 исключены три приостановленных в RF-002e.
Оставшиеся 252 не получили индивидуального допуска в этом пакете.

1. Соберите исходный профиль по `configs/reference/iuphar/v37-offline-005/README.md`
   в новом каталоге. Рядом с `profile-offline.json` сохраните копию
   `configs/reference/iuphar/v37-offline-l2b/profile-offline.template.json`
   под именем `l2b.json`. SHA-256 шаблона равен
   `e964bae9ccf4c782f94163031183b1195beba013194c13839ce86677a592fd44`.
2. Загрузите каждый профиль через `load_profile` с его SHA-256 и
   `require_acceptance=False`. Для `IupharTargetClassificationAdapter`
   укажите `table_contract="3.7.0"`. Сборку и отказ при запросе рабочего
   допуска проверяет `tests/unit/infrastructure/adapters/iuphar/test_v37_l2b.py`.
3. Проверьте идентификатор Delta, версию и ключи Gold v13, как описано выше.
   На всех актуальных строках в порядке `target_id` передайте в
   `classify_batch` только поля `input_columns` из
   `reports/evidence/target-gold-v13/rf004b-replay.json`. Идентификатор
   входа имеет вид `chembl.target:<target_id>`. Запишите три проекции
   в отдельные Parquet, перечитайте и сравните каждую строку. Повторите
   L2B с другим размером пакета. При сравнении 005 с L2B отдельно учтите
   хеш профиля в двух полях.
4. На 9 142 ключах получены 5 525 конкретных подклассов для 005 и
   5 530 для L2B. Остаются 2 643 пропуска Other Protein Target и
   3 612 по всем классам. Эти результаты относятся только к адаптеру.
   Для отката выберите сохранённый профиль 005 с исходным хешем и новый
   каталог результатов. Совместную проверку с другими профилями и запись
   Silver и Gold выполняйте отдельно в #14535 и #14537.

### Семейство и экспериментальная ссылка (RF-002a, #14522)

17 декабря 2026 года в #14521 согласованы 57 локальных названий из
`rf001b-vocabulary.csv` с SHA-256
`6297c4f37918991d4d05eaadcc7b62e25af6a5f712ac295386789f2cc6456cab`.
Синоним `Cyclins (CCN)` сводится к `Cyclins`, категория 949 отложена.
Исторический файл RF-001b отражает состояние до этого решения.
Утверждение названий не даёт разрешения на отдельные назначения.

В `remaining-if-accepted.csv` выберите `Other Protein Target`, пустой
`packet` и `family_plus_function`. В `reports/evidence/target-gold-v13`
сверьте хеши из `rf002a-review.json` с `rf002a-review.csv` и
`rf002a-families.csv`. У всех 727 ID совпали Gold v13, компонент,
accession и вид в Swiss-Prot 2026_04. В Gold стоит `source_unavailable`.
В отдельном экспорте GtoPdb 2026.3.1 точных пар таксон–accession не найдено.
Экспорт содержит поля только для человека, мыши и крысы.

Группируйте по источнику, ключу семейства и таксону. Для 563 разных
аннотаций Swiss-Prot ключом служит SHA-256 полного поля в UTF-8.
Для InterPro учитывайте только тип `Family`. У 647 белков найдено
792 связи с 619 семействами, у 129 из них более одной связи. Остальные
80 остаются в знаменателе. Не складывайте строки групп между собой.

- IPR027640 объединяет 10 кинезинов, включая KIF7 и KIF24 с разной
  ролью в ресничках. Подвижность нельзя выводить для всей группы.
- IPR001353 объединяет восемь субъединиц протеасомы. Шесть из них
  также входят в IPR023332. PMID 15244466 относится к частице 20S.
- По шесть белков в IPR045093 и IPR004241. Каркас кулина отличайте
  от катализа комплексом, а белок ATG8 от рецептора груза.
- Среди восьми белков TNF решение по LTB отложено из-за состава
  комплекса. Контрольные пары всех 13 предложенных подклассов приведены
  в `controls`. Четыре семейства в `requested_separate_family_review`
  требуют отдельного согласования до применения.

Для 2 875 ссылок FUNCTION с ECO:0000269 сверены 2 384 уникальные
записи PubMed. У 16 доступен только заголовок без аннотации.
Ещё 15 публикаций проверены отдельно. Поля с суффиксами `signal` и
`mesh` содержат PMID с признаками в заголовке, аннотации или индексе
MeSH. Имена сопоставлены с полными словами и синонимами длиннее двух
символов. Вид клеток, упоминание гомолога, конструкции или действия
не устанавливают вид и функцию исследованного белка. `kb_form` отмечает
форму с экспериментальной ссылкой, `kb_inference_present` отмечает
присутствие выведенных сведений в FUNCTION. Проверяйте конкретное
утверждение и область опыта по `case_pmids`, включая отрицания GO.
Для MRPS27 исключите PMID 28714366 о MRPS23.

| Глубина AI-проверки | Решение | ID |
|---|---|---:|
| Индивидуальная, по первичным записям и доступным аннотациям | SUPPORT | 58 |
| Индивидуальная, требуется выбор приоритета для BACH2, SPIN4, ZBTB35 | PRIORITY_REVIEW | 3 |
| Индивидуальная, ограничения роли, формы или словаря | HOLD | 115 |
| Скрининг, есть отрицательная аннотация GO | HOLD_GO | 16 |
| Скрининг, обоснованное соответствие словарю не найдено | NO_VALIDATED_MAPPING | 535 |

Скрининг не заменяет чтение полного текста. Из 20 мишеней с GO NOT
четыре проверены индивидуально. У EXOSC4 отрицание экзонуклеазной
активности не исключает связывания РНК. Для NCBP2 отрицание касается
самого связывания РНК. Пересечения проверок HDGFL2, HDGFL3 и GRB7
сведены по ID. Предельный вклад этих 58 предложений при их принятии
составляет 0,634 п.п. из 9 142. Человеческих утверждений и записей
в Gold по этому реестру пока нет.

### Общий подкласс и несколько ветвей IUPHAR (RF-002b, #14523)

В том же архиве выберите `Other Protein Target` с пустым `packet` и
`screen_group = family_864_review`. Сверьте контрольные суммы двух
исходных CSV и `rf002b-review.csv` по `rf002b-review.json`.
Все 144 ID имеют официальный общий подкласс `Other protein targets`.
При подсчёте конкретных подклассов он даёт нулевой вклад.

Воспроизведите пути по родителям `FAMILY_ROWS` в GtoPdb 2026.3.1.
Проверьте множество конечных узлов в экспорте по ID мишени, затем
сверьте каждый accession в поле своего вида. Для 120 разных ID GtoPdb
восстановлено 165 связей с 37 узлами в разрезе мишеней ChEMBL.
Совпали все пути Gold. По таблице `_IUPHAR_target.csv` у 135 мишеней
совпало всё множество, у двух только часть и для семи нет связи.
Храните эти результаты раздельно.

Из 144 записей UniProtKB 2026_04 все ссылаются на соответствующий
ChEMBL ID, 77 также указывают ID GtoPdb. У 142 совпал текущий
accession в видовом поле GtoPdb. Ни одна из 688 вторичных ссылок
или 348 ссылок на изоформы не дала дополнительного точного совпадения.
Вторичные Q91VA5, Q9NWX7 и Q9UGP9 общие у P61964 и P61965.
По ним перенос между WDR5 человека и мыши недопустим.

Пересечение с `historical-id-53.csv` состоит из двух записей.
У BSG, CHEMBL3580492, согласуется HGNC:1116, но для 3127 пусто поле
Human SwissProt. У CHEMBL5139 запись B1AH88 имеет неопределённый статус
существования белка. Для 2879 в поле человека указан P30536, относящийся
к CHEMBL5742. Общий HGNC:1158 не подтверждает слияние записей.
Оба случая оставлены без уточнения.

| Сопоставление ветвей | ID | Контроль |
|---|---:|---|
| Один узел | 125 | У S100A11 отдельно проверено семейство S100. У RASGRP1 тот же узел 915 недостаточен. |
| Конкретная и общая ветви | 3 | У CD33 и CD22 различаются 1000 и 1094. Для CD37 требуется согласование 1047. |
| Перекрытие широких категорий | 11 | Категория 949 не допущена. Маркер CD сам по себе подтип не устанавливает. |
| Требуется приоритет | 5 | Разделить 852 и 1021 для CD38, 1122 и 1123 для RBM39, 1001 и 1123 для XPO1. |

Из 24 совпадений со справочником узлов оставлены 20 локальных
предложений. Отложены три конкурирующие трактовки роли RBP и
человеческий SOS1. Для мышиного Sos1 учитывается функция в комплексе,
описанная в PMID 10499589 и 11524436. Узел 867 не устанавливает
специфичность к модификациям гистонов. В частности, проверьте SP140
по PMID 24267382 и учитывайте каталитическую функцию EP300 и CREBBP.

С отдельным локальным предложением для S100A11 возможный вклад составляет
21 уникальную мишень, или 0,230 п.п. Ещё 123 решения отложены.
В `requested_separate_family_review` перечислены 11 узлов для отдельного
согласования. AI-предложения не меняют официальную метку, профиль и Gold.

### Функция связывания РНК и распознавание m6A (RF-002c, #14524)

Сверьте `rf002c-review.csv` с `rf002c-review.json` в том же каталоге.
Из остатка без пакета для Other Protein Target отобраны 290 ID `RNA`
и пять ID `RNA_m6A`. Пересечений с 70 строками `review-rrm.csv` и
предыдущими четырьмя очередями нет. Роль проверяйте для конкретных
accession и вида. В строках скрининга контекст из FUNCTION приведён
по UniProtKB/Swiss-Prot 2026_04, UniProt Consortium, CC BY 4.0.
Он сокращён, ссылки на статьи перенесены в `function_pmids`.

Для GO сопоставляйте таксон, квалификатор, код доказательства и ссылку.
В исходных записях Molecular Function встречаются 10 542 `enables`,
45 `contributes_to` и 15 `NOT|enables`. Все 15 отрицаний у восьми
мишеней сверены с `go-negative.csv`. Вклад в функцию комплекса не
доказывает самостоятельную роль компонента. Отрицание экзонуклеазной
активности EXOSC9 совместимо со связыванием AU-богатых элементов
(PMID 11782436). Для NUDT16L1 не переносите декэпирование с NUDT16.

У всех 295 есть GO:0003723, у 259 по этому термину только HDA.
Массовые исследования PMID 22658674 и 22681889 выявляют контакт с
РНК. Для отдельного назначения требуйте данных о роли или специфичном
контакте. У RSL1D1 проверьте, что опыт в PMID 16213212 относится к
другому белку, RPL26. У HNRNPK исключена отозванная работа PMID 16360036.

| Вход | Предложенный результат | ID |
|---|---|---:|
| RNA | RNA-binding proteins (RBPs) | 39 |
| RNA | Более специфичное семейство, включая 11 рибосомных белков | 27 |
| RNA | Воздержание, включая 46 индивидуальных разборов | 224 |
| RNA_m6A | N6-methyladenosine readers | 5 |

Для YTHDF1–3 учитывайте распознавание модификации YTH-доменом
(PMID 42937659). Для IGF2BP2 и IGF2BP3 сопоставляйте метилированные
и контрольные зонды (PMID 29476152, поправка PMID 43187698).
Вывод не предполагает исключительной специфичности IGF2BP3
(PMID 39198433). Сам по себе RRM не даёт такой метки.
Для PRRC2A, PRRC2C и ZBTB48 перенос отклонён. Привлечение фермента
не доказывает способность белка самостоятельно считывать модификацию.

Из 117 индивидуальных AI-разборов 71 дал предложение. Ещё 178 ID
остались без назначения после скрининга. Восемь пересечений проверок
сведены по ID. Возможный вклад 0,777 п.п. учитывайте отдельно от
квалифицированного результата. В Gold изменений нет.

### Семейства без экспериментальной ссылки FUNCTION (RF-002d, #14525)

Отберите 329 уникальных ID `family_only` для Other Protein Target без
пакета. Сверьте `rf002d-review.csv` и версии источников по
`rf002d-review.json`. Для всех ID проверены полные записи UniProtKB
2026_04 и одноимённые видовые поля GtoPdb 2026.3.1. Прямых соответствий
GtoPdb нет. Поле `function_context` даёт сокращённое начало описания
Swiss-Prot (UniProt Consortium, CC BY 4.0). В текстах FUNCTION нет
экспериментальных ссылок ECO:0000269 на PubMed. В библиографии самой
записи встречаются дополнительные экспериментальные работы.

Для повторения поиска по библиографии UniProtKB проверьте пометки
о функции, активности, субъединицах, взаимодействиях, структуре,
связывании, идентификации, характеристике, мутациях и инактивации.
Исключите массовые исследования по пометке LARGE SCALE. Отдельно
выберите экспериментальные `enables` Molecular Function, кроме
GO:0005515, GO:0042802 и GO:0042803. Объединение 428 и 146 PMID даёт
553 уникальные публикации для 212 ID. Повторяется 21 PMID.
Это ссылки для поиска. Доказательства конкретных решений указаны
в `case_pmids`. Не суммируйте производные аннотации одного опыта.

Из 244 разных записей о семействах Swiss-Prot выделены группы для
проверки. У 300 белков найдены записи InterPro типа Family, у 80
из них больше одной. Сверяйте полные семейства и паралоги отдельно.
В API InterPro у IPR043136 и IPR007191 статус 410. Оба идентификатора
исключены. Для BTN2A1 проверены IPR050504 и прямой опыт PMID 32155411.
У EXOC4 сохраняется IPR039682.

| Решение AI-проверки | ID | Пример ограничения |
|---|---:|---|
| PROPOSE | 41 | Подтверждённая роль в пределах семейства, включая 10 аннексинов. |
| HOLD_CASE | 32 | У ANXA2P2 статус существования белка 5. У Srrm1 есть отрицание GO:0003723. |
| HOLD_INDIRECT | 2 | Для Larp1 мыши и Srsf6 крысы прямое связывание изучено на человеческом белке. |
| FAMILY_ONLY | 233 | У CA11 и DPYSL3 семейство не доказывает катализ. |
| KB_ONLY | 21 | Не установлен независимый функциональный признак и нет записи InterPro типа Family. |

Для 146 белков перечислены изоформы. У Ddit3, Atf6, Maff и растительного
TUBB6 статус PE2 сохранён. Проверены данные о комплексе, процессинге
и экспериментальных конструкциях. Не считать эти опыты доказательством
экспрессии любой изоформы. При рассмотрении 75 индивидуальных решений
учтены пять пересечений. Остальные 254 ID прошли скрининг и сохранены
без назначения. Уникальный потенциальный вклад составляет 0,448 п.п.
Изменений в Gold и производственного допуска нет.

### Функция без семейной аннотации (RF-002e, #14526)

Для 295 ID `function_only` без пакета сопоставьте `rf002e-review.csv` с
`rf002e-review.json`. Отсутствует поле SIMILARITY в записях Swiss-Prot,
хотя у 247 белков есть ссылки на InterPro типа Family. Для 183 белков
перечислены изоформы, для 215 имеются ссылки на PDB. Поля с доменами,
границами цепей, фрагментами FUNCTION и SUBUNIT взяты из UniProtKB
2026_04 (UniProt Consortium, CC BY 4.0). Проверяйте состав комплекса,
вид белка в структуре и форму в эксперименте отдельно. Структура без
лиганда сама по себе не доказывает селективность связывания.

Объединение 1 087 PMID из FUNCTION с ECO:0000269 и 544 PMID из
экспериментальных аннотаций Molecular Function даёт 1 419 работ.
Повторяются 212 PMID. Отбор GO совпадает с RF-002d. У ARAP3 и HLA-B
отрицания сохранены. Список XML включает дополнительные источники
индивидуальных разборов. У 189 ID поле `anchor_pmid` отсылает к фразе
в FUNCTION, у 104 к группе ссылок. Для поиска среди них использовано
пересечение слов с резюме. Этот поиск не влияет на назначение метки.
У MFGE8 и IGHG4 привязка к отдельной фразе отсутствует. Вывод по
публикации в `claim` проверяйте по `case_pmids`. В 196 случаях проверка
ограничена резюме, без назначения. Для 99 ID сопоставлены 110
индивидуальных AI-заключений. Независимое одобрение человеком отсутствует.

| Решение | ID | Основание |
|---|---:|---|
| PROPOSE | 32 | 14 считывателей метиллизина, 2 ациллизина, 6 РНК-связывающих белков, 9 факторов транскрипции, BID. |
| HOLD_CASE | 63 | Например, ELMO1 регулирует комплекс с DOCK2. Для Rho GEF требуется собственная роль в обмене. |
| HOLD_MULTIPLE | 1 | У AIMP1 показаны связывание тРНК и внеклеточная роль p43. Не считать дважды. |
| HOLD_SPECIES | 1 | У мышиного Tp53bp1 проверено связывание хроматина. Прямая структура с меткой получена для белка человека. |
| CHECK_PROJECTION | 2 | В снимке GtoPdb 2997 найдены P15813 и P11609. В мышином поле два accession. Узел 852 слишком широк для назначения. |
| HOLD_REVIEW_ONLY | 1 | У MFGE8 PMID 19204935 ведёт на обзор. |
| FUNCTION_ONLY | 195 | Из наблюдения не следует проверенное соответствие согласованному подклассу. |

Потенциальный вклад составляет 0,350 п.п. Пересечений с предыдущими
реестрами нет. При объединении реестров обязательно примените
`audit.prior_candidate_holds` из `rf002e-review.json` перед отбором на
допуск. При проверке IKBKG выявлено, что правило IκB в RF-001b требует
узел BCL3. Из 58 предложений RF-002a отложены CHEMBL1926493,
CHEMBL2898 и CHEMBL3407. Сохраните исходный реестр неизменным.
В RF-002a–e остаётся 220 уникальных предложений. Изменений Gold нет.

### Проверка роли белков пяти групп (RF-002f, #14527)

Используйте 133 уникальных ID с пустым пакетом для Other Protein Target
в `remaining-if-accepted.csv`. По каждой строке `rf002f-review.csv`
сопоставьте таксон, единственный компонент, форму, прямые наблюдения
в `case_pmids` и ограничения в `limitation`. Механизм проверяйте по
первичной работе. Краткие фрагменты FUNCTION и SUBUNIT, домены, границы
продуктов и ссылки PDB получены из UniProtKB 2026_04 (UniProt Consortium,
CC BY 4.0). Отбор источников тот же, что в RF-002e. Объединение 562 PMID
из FUNCTION с 498 PMID из GO даёт 902 работы, из них 158 общих для обоих
источников. Отрицания у пяти мишеней проверяются по конкретному термину.
Не используйте IPR043136 у MEFV.

| Группа | ID | Предложено | Критерий и отрицательный пример |
|---|---:|---:|---|
| cytoskeleton | 43 | 4 | Для промежуточных филаментов требуется структурная роль, как у VIM и LMNA. Связывание с микротрубочками не делает MAPT тубулином. |
| coregulator | 39 | 10 | Проверяйте собственный сигнал белка. CCND1 активирует киназу. Принадлежность к комплексу регуляторов не доказывает контакт с РНК. |
| GTPase_regulator | 29 | 5 | Нужен прямой обмен на субстрате семейства Rho. Исключайте GAP, адаптеры и факторы обмена для eIF2, ARF или Ras. |
| growth_factor | 13 | 0 | Согласован только лиганд FGF1. Для IGF не подходит семейство связывающих их IGFBP. Важны процессинг и роль корецептора у CRIPTO. |
| protease_inhibitor | 9 | 0 | Измеряйте ингибирование конкретной протеазы и проверяйте форму. Примером ограничения служат разные варианты APP. В словаре нет общего подкласса ингибиторов. |

Дополнительно разобраны функции, выходящие за пределы начальной группы.
Для человеческого tau есть данные PAR-iCLIP в нейронах (PMID 28683104),
хотя опыты с очищенным белком показывают риск неспецифического связывания.
Для APC проверены результаты по полноразмерной форме в клетках RKO
(PMID 43010878). Не переносите на неё все свойства укороченной формы.
При разборе KIF20B, KIF18A, KIF5B и CENPE сохраните исходный класс.
Вопрос о роли моторной АТФазы относится к отдельной проверке родителя.
Для C1QBP не подменяйте m5C меткой m6A. Для мышиного Dock5 отдельно
сверены положительные результаты на Rac1 и Rac2 и отсутствие эффекта на
RhoA и Cdc42. Имя группы не означает активность на каждом её члене.

В `audit.controls` файла `rf002f-review.json` приведены пять пар
контролей по публикациям вне проверяемых 133 ID. В каждой паре
различаются роль и её возможная ошибочная интерпретация. Пары включают
ID из других реестров, поэтому по ним нельзя оценивать точность на
слепой выборке. Их вклад в прирост равен нулю. Уникальных предложений
AI-проверки 19 (0,208 п.п.), без индивидуального утверждения человеком,
записи в Gold и изменения официальных атрибутов IUPHAR.

### Проверка идентичности и недостатка данных (RF-002g, #14528)

Для воспроизведения сверяйте `rf002g-review.csv` с `rf002g-review.json`.
Все 216 ID относятся к одиночным мишеням с одним белковым компонентом.
Проверьте таксон, идентификатор компонента, флаг вида, прямую ссылку
ChEMBL, альтернативные формы и вторичные accession. В UniProtKB 2026_04
найдены 195 курируемых, 18 некурируемых и 3 неактивных записи.
У 179 записей перечислены 833 вторичных accession, у 114 есть изоформы.
Сокращённые сведения о функциях, доменах и субъединицах получены из
UniProtKB (UniProt Consortium, CC BY 4.0). Источники, версии и контрольные
суммы для проверки форм приведены в `audit`.

| Исходная группа | ID | Предложения | Остальные решения |
|---|---:|---:|---|
| eligibility_hold | 103 | 2 | 81 неоднозначное совпадение, 2 конфликта родителя, 3 неактивные записи и 15 других ограничений. |
| evidence_gap | 113 | 9 | 32 отказа после проверки случая, 2 проверки проекции, 70 ограничений по функциональным данным. |

Для 81 ID извлеките числовые ссылки из `match_evidence_ids` и проверьте
пару `targetId` и `taxonId` в проекции GtoPdb. Получено 70 наборов с
одним кандидатом, 10 с двумя и один с тремя. Из 93 строк у 92 есть
accession. Совпадений с первичным или вторичным accession нет. Сохраните
конфликт даже при единственном кандидате. Например, у PRPF4 и PRP4K
разные первичные идентификаторы. У MT-CO3 и NDUFS3 отдельно проверяйте
роль субъединицы и название активности. Для KCTD8 и KCTD16 требуется
сверка обратных ссылок с областью проекции.

У трёх ID поле `tax_match=False` отражает отсутствие текущего таксона.
Подтверждены архивный таксон и совпадение контрольных сумм компонента
ChEMBL 37, UniSave и UniParc. Условия возврата в `audit.identities`.
Не заменяйте accession автоматически.

- CHEMBL3713007. P01562 разделён между двумя генами. Проверены разные
  предшественники и совпадающие зрелые цепи. Функция цитокина поддержана,
  выбор записи для мишени отложен.
- CHEMBL3832948. При сопоставлении дистрогликана важны отличия
  предшественников и гликоформы.
- CHEMBL5303549. Совпадение NGF собаки с A0A8I3PYI3 не разрешает
  подмену белком динго, химерой или расширение правила FGF1.

Для CHEMBL2096 наименование MHC class II противоречит компоненту 438,
который совпадает с префолдином 6 крысы. Для Q39830 отличаются длины
компонента и связанного RefSeq. Назначений для этих записей нет.
Два предложения для TrEMBL касаются собачьих IL31 и TTR.
У IL31 проверена привязка структур 9UK5 и 9VP0, у TTR дополнительно
подтверждено семейство белка в сыворотке. Не считайте три модели RefSeq
независимыми опытами или доказательством конкретной изоформы.

Из 216 ID 64 разобраны индивидуально, 82 проверены на уровне идентичности
и конфликта, 70 прошли проверку достаточности доказательств. Вклад 11
уникальных предложений AI-проверки составил бы 0,120 п.п. Требуется
отдельный допуск. Записей в Gold нет.

### Пересмотр отложенных решений (RF-002h, #14529)

Выберите 129 ID Other Protein Target с непустым пакетом из
`remaining-if-accepted.csv`. Проверьте равенство строк `reviewed.csv`,
затем по ID сверьте предложение, статус, основание, ограничение и
доказательства в семи `review-*.csv`. Для сравнения используйте хеши
в `rf002h-review.csv` и правила сериализации `rf002h-review.json`.
Предыдущие решения остаются в полях `prior_*`. В 149 разных ссылках на
PMID проверено наличие записи. Сокращённые описания функций взяты из
UniProtKB 2026_04 (UniProt Consortium, CC BY 4.0). Для повторного
рассмотрения сверяйте `delta` и `reopen_condition`. Одобрение
названия подкласса в RF-001b не означает утверждения мишени.

Исходное распределение включает 68 неоднозначных случаев, 40 на
рассмотрении специалиста, 13 с недостаточными данными, 7 конфликтов и
1 отклонённую гипотезу. Вне 26 независимых AI-проверок проведена сверка
предыдущих заключений для 103 записей. Не пересматривайте отклонённый
перенос Transferase на SCP-2 комара без нового основания.

- У четырёх шаперонов подтверждён общий уровень Other protein targets.
  АТФазная активность не разрешает автоматически менять родительский
  класс. На них приходятся все четыре общие метки в этом наборе.
- Для шести ранее предложенных пользователем назначений проверены
  восемь пар. Единственная связь один к одному относится к Prkab2.
  Q7TQI6 в GtoPdb соответствует 36 конечным остаткам Q6PAM0, но не
  указан вторичным идентификатором этой записи. Конфликт сохраняется.
- У Zbtb7a проверена вторичная ссылка B2RRP7. У RPL22 и RPL17
  проверьте `decision_status` даже при снятом флаге `parent_conflict`.
  У обеих записей в Gold остался `ambiguous_match`.
- Для SRSF3 и SART3 сохраняйте положительные аннотации и отрицания
  с контекстом эксперимента. Связывание U6 не разрешает спор о U4.
  Ссылку PMID 12941800 для SREBF2 проверяйте отдельно из-за риска
  смешения SRBP-2 и стерол-регулируемого транскрипционного фактора.

Различайте общий контакт с РНК и распознавание метилированного
аденозина. Для HNRNPC проверяйте доступность участка РНК после
изменения структуры (PMID 25719671, 26343757 и 40373918).
Для HNRNPA2B1 сравните PMID 26321680 с 29379020 и 41662154.
Для IGF2BP1 рассмотрите сравнение зондов в PMID 29476152 и результаты
PMID 32245947. Поправка PMID 43187698 относится к дополнительному
рисунку 4c с данными MYC. Не переносите автоматически результаты
для доменов куриного IMP1 на человеческий белок.

Повторный запрос QuickGO по P84103 и Q15020 подтвердил две
отрицательные и две положительные аннотации из снимка. Результат
доступен в `audit.negative_refresh`.

После сверки предлагаются две локальные метки. Для HNRNPC оставлен
уровень RNA-binding proteins (RBPs), для IGF2BP1 предложен
N6-methyladenosine readers с ограничением по контексту РНК.
HNRNPA2B1 остаётся неоднозначным. В остальных 127 строках сохранены
предыдущие статусы, включая 66 неоднозначных случаев и все 7 конфликтов.
Дополнительное покрытие составило бы 0,022 п.п. В RF-002a–h после
исключений RF-002e остаются 252 предложения. Изменений Gold, утверждений
человеком и межвидовых переносов в RF-002h нет.

### Проверка ферментов на снимке Gold v13 (RF-003a, #14530)

В `remaining-if-accepted.csv` отберите 406 строк Enzyme. По
`target_id` сопоставьте их с Gold v13 и `rf003a-review.csv`.
Все 406 имеют `Unresolved enzyme subclass` в `effective_subclasses`.
Среди них 87 строк из `review-enzyme-new.csv` и 6 из
`review-owner.csv`. Остальные 313 проверяйте по индивидуальным
основаниям из исходного реестра. Контрольные суммы находятся в
`rf003a-review.json`. Для 400 активных записей совпали таксоны и
идентификаторы. Три расхождения таксонов и три удалённых записи
требуют восстановления идентичности.

Сверьте номера EC из ChEMBL и UniProtKB 2026_04 с ENZYME от
04.11.2026 (SIB Swiss Institute of Bioinformatics, CC BY 4.0).
Для ChEMBL получено 399 действующих полных и 103 частичных кода,
для UniProtKB 419 и 101 соответственно. Единица подсчёта здесь —
пара мишени и кода в источнике. Перенесённых и удалённых полных
кодов в этих наборах нет. У 99 ID в объединении присутствуют
несколько групп полных действующих EC. При отборе только реакций
UniProt с ECO:0000269 и PMID остаётся 46 таких ID. Повторное
использование одной публикации в GO не даёт независимой проверки.
Краткие описания функций приведены по UniProt Consortium (CC BY 4.0).

1. Проверьте 32 ID из `blocked-parent.csv` внутри 87. У 31 E3 слово
   ligase расходится с группой EC 2. У DLAT слово dehydrogenase
   относится к комплексу. В Gold у всех сохранён `requires_review`.
   До отдельного решения по родителю оставьте подкласс открытым.
1. Вызовите `project_effective_subclass` в версиях 1.1.0 и 1.2.0 на
   всех 9 142 строках. Сохраните исходный массив там, где проекция
   не применяется. Сравните с `projection-9142.csv`. Обе проекции
   воспроизведены без расхождений. Из 171 срабатывания
   `Multifunctional` 12 уже входят в `pending.csv`, ещё 159 входят
   в эти 406. Заполненный `target_working_subclass` сам по себе
   не меняет показатель покрытия.
1. Сопоставляйте препарат с конкретной формой белка. Для RNGTT
   учитывайте различия hCAP1a и hCAP1b (PMID 9473487, 9512541).
   Для GNE3 описана только киназная активность (PMID 18815882).
   Отозванная работа о HDAC6 (PMID 39567688) исключена.
   Для регуляторной β-цепи CK2 сопоставьте структуру комплекса
   (PMID 11574463) с аннотацией фосфорилирования (PMID 15723517).
   Отдельно проверяйте отсутствие собственной активности у
   каталитически неактивных гомологов и вспомогательных цепей.

Из 406 повторных AI-проверок 116 включали подробный разбор
конкретного случая. Для остальных 290 обновлены проверка EC и сверка
прежних оснований с аннотациями. Библиография не означает прочтения
всех полных текстов. Сверка идентичности с ChEMBL опирается на
сохранённые компоненты и обратные ссылки UniProt. Дополнительное
обращение к API ChEMBL завершилось по таймауту. Для структур в
`audit.rcsb_fasta` сравнивались полные последовательности из FASTA.
У 6YSY соответствия Q28641 нет. Для CHEMBL2730 отдельно сохранены
два заключения по TG2 и расхождение с предложением Transferase.
Новая работа (PMID 38959038) требует повторного разбора формы.

Предложено 14 локальных решений из 406, или 0,153 п.п. от всей
выборки. Шесть относятся к Multifunctional из 159, шесть к
Regulatory enzyme subunit. По одному предложению относятся к
Oxidoreductase и Isomerase. Для последней проверьте EC 5.6.1.8 и
роль тяжёлой цепи. Остальные 392 ID сохранены с причиной отказа
или отсрочки. Новых утверждений человеком и изменений Gold нет.

### Рецепторы, каналы и переносчики (RF-003b, #14531)

Сопоставьте `rf003b-review.csv` с 293 Receptor, 90 Ion Channel и
37 Transporter из `remaining-if-accepted.csv`. Версии источников,
контрольные суммы и параметры сверки находятся в `rf003b-review.json`.
У 404 записей совпали таксон и идентификатор. У 15 исходных записей
UniProt статус удалённой записи и у одной отличается таксон.
Семь Uncharacterized protein остаются в знаменателе. Подбор по
имени для них исключён.

Для воспроизведения сверки используйте `rf003b-pairs.csv`. В 585
исходных парах отберите получателей из этих 420 ID. Сопоставьте
380 пар со 150 получателями и 251 донором по двум идентификаторам.
Проверяйте поля донора и получателя раздельно, в том числе класс,
решение Gold v13, таксон, ссылки на функцию и отрицательные аннотации.
В `review-orthology.csv` все 32 проверенных ранее ID относятся к другой
очереди. В текущую входят шесть ID из `review-role.csv`, пять из
`review-focus-final.csv` и три из `review-owner.csv`.

- Сверьте GeneID или Swiss-Prot в NCBI и уникальность локуса донора.
  Затем проверьте направление и тип связи в Ensembl Compara.
  Однозначная связь один к одному отмечена для 57 пар. У 18 также
  указано совпадение идентификатора белка реципиента. У четырёх
  из 380 пар различаются родительские классы. Не переносите
  Ligase на GnRHR и Transferase на коактиватор ядерного рецептора.
  Проверяйте прямое членство в семействе для Nuclear receptor.
- Для Taar7b мыши и крысы сопоставьте AAV70142.1 и AAV70131.1 с
  полноразмерными формами без метки в PMID 22545963. Не учитывайте
  химеры других паралогов. Для HRH1 морской свинки сохраните
  возражение по ссылке на TRPC2 мыши. Аннотация PMID 10998353
  не объясняет связь с HRH1, полный текст проверить не удалось.
- Для CaV1.1 кролика отдельно проверьте взрослую форму и положение
  165 (PMID 30638110). Для TREK-1 крысы сведения о механизме на
  человеческом белке недостаточны. Вспомогательная субъединица
  не получает функцию поры. У переносчиков различайте принадлежность
  семейству и измеренный транспорт. В частности, сравните rNETb
  и 617-остаточную форму (PMID 10196144 и 9495547).

Повторно проверены 420 ID, в том числе подробно разобраны 92.
При 328 сверках аннотаций и ранее установленных причин использован
статус `AI_IDENTITY_AND_ROLE_SCREEN`. Библиография не означает
проверки всех полных текстов. Описания функций приведены по
UniProt Consortium, UniProtKB 2026_04, CC BY 4.0.

Возможный прирост составляет 25 ID (0,273 п.п.), включая 14 GPCR,
один потенциалзависимый канал, девять SLC и одну субъединицу V-АТФазы.
Три предложения SLC для TrEMBL ограничены семейством и связаны с
экспериментальными работами через GenBank. У 15 из 25 есть пары,
в том числе у 10 есть связь один к одному. Вклад переноса от донора
равен нулю. Использованы собственные данные реципиентов. По CHEMBL4892
и CHEMBL5799 оставлены расхождения оценок. Все 395 воздержаний
сохранены, новых утверждений человеком и изменений Gold нет.

### Мишени без родительского класса (RF-003c, #14532)

Выберите 43 пустых `effective_class` из Gold v13. Сопоставьте с
`review-parent.csv` и `rf003c-review.csv`. В `rf003c-review.json`
проверяйте хеш экспортированного Parquet отдельно от физических
файлов Delta. При сверке всех 64 полей экспорта с 9 142 актуальными
строками Delta различий нет. В реестре приведены отдельные решения по
родителю и подклассу, ограничения и условие пересмотра по каждому ID.
Версия UniProtKB 2026_04, фрагменты описаний по UniProt Consortium,
CC BY 4.0. Проверено 43 ID, в том числе два повторно другой AI-проверкой.

В исходном пакете 21 гипотеза родителя и 10 зависимых гипотез подкласса.
В двух последовательных исследовательских профилях из #14561 суммарно
21 решение по родителю. Общих ID всего 13. На 11 совпадает метка.
По CHEMBL2669 расходятся интерпретации роли регуляторной цепи PP2A,
по HMGA1 требуется установить приоритет архитектурной роли и наблюдения
лиазной активности (PMID 19465398). Оба подкласса отложены.

| Прочитанный результат | Родителей заполнено | Пустых L1 | Конкретных L2 | Прирост L2 |
| --- | ---: | ---: | ---: | ---: |
| Gold v13 | 9 099 | 43 | 5 525 | 0 |
| Архив 0025 | 9 114 | 28 | 5 525 | 0 |
| Архив 0025-enzyme | 9 120 | 22 | 5 525 | 0 |

Восемь новых массивов с `Unresolved enzyme subclass` не дают прироста.
В последней строке 17 новых решений имеют статус resolved, четыре —
requires_review. Это сохранённые результаты изолированных запусков.
Допуска к замене исходного среза и производственной записи нет.

- Для ACTR3 поддержана гипотеза структурной роли в комплексе Arp2/3.
  Для ATF2 в 1T2K проверьте фрагмент 354–414 с заменой C369S.
  Для LGALS9C не переносите измерения на паралоге LGALS9.
  Для RPL9 сверены 192 остатка P32969 в 9VXN. Для URB2 ассоциация
  с ядрышком не доказывает постоянного членства в рибосоме.
- Четыре субъединицы ядра комплекса I сохранены с ограничением по
  роли. Для овечьей MT-CO2 обе метки остаются открытыми. Не переносите
  реакцию целого комплекса на отдельную цепь. У MT-ND4 в 5XTD есть два
  расхождения с P03905. В 9I4I совпали 459 остатков.
- У HSD11B1 и JAK1 разошлись оценки применимости функций нативного
  белка к фрагменту. Подклассы остаются открытыми. Для TIMM50 проверьте
  возражение в PMID 32484316. Для ZNF436-AS1 и трёх других записей
  сверены шесть форм в приложении к PMID 39794466. В
  `audit.primary_supplement` указаны адреса ячеек и границы совпадения.

В повторном разборе 22 гипотезы родителя разной степени уверенности.
Для 21 мишени нет предложения. Пять условных гипотез L2 относятся
к YBX1, ZBTB44, ATF2, ZKSCAN2 и RPL9. Не переносите их в перечень
назначений до отдельного утверждения L1 и проверки каждой пары.
Все 43 ID остаются в знаменателе. Изменений Gold и одобрений человеком нет.

## RF-004a. Изолированный профиль L2A для chembl_target 3.7.0

Правило `reviewed_proteolysis_v1` действует только для CHEMBL4105913,
Sppl2a крысы (10116), D3ZNG3, компонент 17765, одиночный белок
Signal peptide peptidase-like 2A. Владелец ранее согласовал пару Enzyme
и Hydrolase именно для этого ID. Дубликат в исходном списке учтён один раз.
Основание и ограничения AI review приведены в строке CHEMBL4105913
`reports/evidence/target-gold-v13/rf001a-review.csv`. Сверены RefSeq
NP_001101240.1 и данные о протеолизе в PMID 29359565. Точное совпадение
экспериментальной конструкции с записью TrEMBL не установлено.

Справочник ролей и реакций требует другой формы доказательства.
Поэтому после существующих решений и проверки EC добавлена отдельная
проверка активности. Она разрешает один локальный L2 при однозначном
родителе Enzyme, отсутствии рабочего подкласса и EC, единственном
диагностическом коде source_unavailable и совпадении всех полей компонента.
Сохранены этот код и исходные признаки. Поля EC и IUPHAR не дополняются.
Другой вид, другая форма, дополнительный компонент, расхождения источников,
новая аннотация или другой профиль исключают применение. CHEMBL5280
и остальные выводы AI review не включены в это правило.

1. В новом пустом каталоге соберите V37 по инструкции
   `configs/reference/iuphar/v37-offline-005/README.md`.
   Сохраните все входные файлы и `profile-offline.json`.
2. Скопируйте `configs/reference/iuphar/v37-offline-l2a/profile-offline.template.json`
   в этот каталог под именем `l2a.json`. Проверьте SHA-256
   `7a64a7b0b00fd4923d7d845603fc1c58a53cc34cfaf620b3b2b7c0fd6b486db4`.
   Используйте `load_profile` с этим хешем и `require_acceptance=False`,
   адаптер с `table_contract="3.7.0"`. Сборка и проверки отказа приведены в
   `tests/unit/infrastructure/adapters/iuphar/test_v37_l2a.py`.
3. Для сравнения передайте обоим адаптерам одинаковые исходные поля
   по всем актуальным ID Gold v13 в порядке target_id. Состав полей,
   хеши и результат повторного чтения Parquet приведены в
   `reports/evidence/target-gold-v13/rf004a-replay.json`.
   Для возврата выберите сохранённый `profile-offline.json` с хешем 005
   и отдельный каталог вывода. Не перезаписывайте таблицы.
   Рабочий допуск не изменён.

## RF-004c. Совместная регрессия L2C

Используйте только изолированную сборку V37 из раздела RF-004a.
Добавьте в каталог сборки шаблоны L2B и L2C под отдельными именами.
Для L2C используйте `configs/reference/iuphar/v37-offline-l2c/profile-offline.template.json`
и SHA-256 `a9c5167b082a0f9abcd92226be06cd2b619e5a7a2bfab36c5fb2cdf90db05bc2`.
Оба правила действуют после прежних решений. Состав согласованных ID
не расширяется. Рабочий допуск и проекция 1.2.0 запрещены для кандидата.

1. Сверьте идентификаторы Delta и хеш ключей с
   `reports/evidence/target-gold-v13/rf004c-regression.json`.
   Восстановите входы адаптера по `input_fields`, передайте
   `input_row_id="chembl.target:" + target_id`. Читайте все актуальные
   строки Gold v13 в порядке target_id пакетами по 300. Сохраните
   target_id и проекцию в Parquet отдельно для 005, L2A, L2B и двух
   запусков L2C. Для отката повторите 005 с исходными входами.
2. После чтения проверьте уникальность ключей и сравните все
   `compared_fields`. Отделите два поля профиля из `technical_fields`.
   Для каждого нового подкласса проверьте только изменение L2 и его
   доказательства. Выборки L2A и L2B не пересекаются. В объединённом
   профиле 5 531 конкретная метка на 9 142 мишени. В обеих выгрузках
   L2C совпали байты. В исходном снимке Gold нет исторических строк,
   исходные таблицы открыты только для чтения.
3. Запустите `python -m pytest tests/unit/infrastructure/adapters/iuphar/test_v37_l2a.py tests/unit/infrastructure/adapters/iuphar/test_v37_l2b.py tests/contract/test_target_candidate_decision.py`.
   Пять контрольных строк RF-002 проверяют стабильность прежних решений.
   Для шести одноимённых белков другого вида сохраняются официальные
   идентификаторы и общая метка. Строки разработки исключены из оценки
   независимой точности.
4. Проверяйте чтение без эталона отдельно. Прежде в L2B подстановка
   Cyclins проходила у 2 643 ID за пределами пяти адресных назначений.
   При отсутствии доказанного семейства допустимы только исходные
   официальные метки либо пустой список. Для L2B и L2C отклонены
   по 7 929 подмен списка, 272 удаления и 20 подмен доказательств.
   Подгруппа по-прежнему необязательна.

**Допуск NO-GO.** При проверке формы перед записью обе схемы ChEMBL
3.7.0 проходят на 9 142 общих ключах Silver v24 и Gold v13.
Из 10 714 строк Silver выбираются только соответствующие ключам Gold.
Для формы Gold используются индекс, признаки DQ и описание из Silver.
В тесте Silver время начала из метаданных запуска служит контрольной
меткой времени. Это проверка формата в памяти.

Дополнительная сверка с эталоном через `build_candidate_decision_model`
отклоняет CHEMBL3879864, CHEMBL4523281 и CHEMBL6066961 во всех четырёх
профилях. В данных EC есть accession и ID компонента. В доказательствах
рабочего подкласса оба значения отсутствуют. Сохраните исходные решения
и разберите связывание компонента отдельно. Из одних полей опубликованной
проекции Composite Gold 1.7.0 нельзя воспроизвести шесть новых решений,
которым нужен исходный состав мишени. Проверка формы не заменяет
квалификацию обоих путей записи. Не восстанавливайте пропущенные
признаки из предлагаемой метки.

### Независимая проверка расширения и потерь подклассов (RF-005a, #14536)

Это **инкрементная** поставка по #14536 (`Refs`, не закрытие issue): критерии
690/31, 22 предложения, потери подкласса, контрольный набор и NO-GO закрыты
здесь; критерий 1 (полный независимый разбор 613+72) остаётся открытым.

Результаты этой проверки **не прибавляются** к 3 617 мишеням L2.
Используйте `rf005a-review.json`, `rf005a-review.csv`,
`rf005a-subclass-losses.csv`, `rf005a-proposals-22.csv` и
`rf005a-control-set.json` в `reports/evidence/target-gold-v13/`.
Сверка начинается с `qualification.json`: Delta ID, версия, хеш профиля
и `sorted_target_id_lf_sha256` отделяют исходную Gold v11 от изолированной
копии той же версии.

| Сравнение | Счётчик | Не суммировать с |
| --- | ---: | --- |
| Расширение относительно исходной Gold v11 | 685 (613 `resolved`, 72 `requires_review`) | 690 / 31 / 22 |
| Заполнения / смены класса vs рабочий профиль | 690 / 31 (все 31 = RF-006) | 685 |
| Отдельные предложения подклассов | 22 (13 class match, 9 class conflict, 0 subclass match) | 685 / 690 |
| Потери конкретного подкласса vs рабочий профиль | 2 | любые приросты L2 |

Воспроизведение списка из 685 уникальных ID в этом дереве **заблокировано**:
нет выгрузки Gold parquet `c7824ef961f9198da61275b3af00ec41ff20057d5ca411f614fc4b940b451d2d`
и исходной таблицы Gold v11. RF-008 по-прежнему покрывает только 22 + 90
контролей; пересечение с расширением равно нулю. Из доступных входов
незалежно сверены: 41 запись `evidence-005` (только идентичность/таксон,
без повторного использования AI-вердиктов разработки), 22 предложения из
`v37-subclass-review-provenance.json`, пересечение `CHEMBL3708161` и две
потери подкласса.

Причина потерь `CHEMBL2364674` и `CHEMBL2364679`: в ChEMBL
`species_group_flag=true` для родовых организмов Aspergillus (5052) и
Trichophyton (5550), а UniProtKB 2026_04 связывает Q4WLT4 и Q4JEY0 с
более узкими таксонами 330879 и 5551. Классификатор возвращает
`target_taxon_not_specific`. Искусственный перенос подкласса запрещён.
Отрицательные и регрессионные примеры — в
`tests/unit/iuphar_target_class/test_rf005a_subclass_losses.py`.

**Производственное решение — NO-GO.** Нет человеческих утверждений, список
685 ID не воспроизведён, потери подкласса не устранены, допуск писателей
не совпадает. AI review не заменяет проверку человеком.

### Повторная проверка исходной Gold v11 и всех 685 решений (RF-005a.2)

Этот протокол заменяет вывод первой проверки о недоступности снимка.
В каталоге `reports/evidence/target-gold-v13/` используйте
`rf005a-independent.json` и три CSV с тем же префиксом `rf005a-`.
Первичный протокол сохранён для истории.

1. Сверьте ID Delta, хеши журналов и профилей в `snapshots`. Прочитайте
   версии 11, 12, 13 одной таблицы из `i005-a2/full`. Сравните актуальные
   записи по target_id, entity_id, таксону и компоненту. Все три версии
   содержат по 9 142 уникальных ключа. Из 728 пропусков класса в исходной
   v11 заполнены 644 в v12 и ещё 41 в v13. Сохранены все исходные классы.
   У таблицы из `v13q-897083/full` тоже есть версия 11, но другой Delta ID.
   На ней класс и подклассы совпадают с v13, хеш профиля другой.
2. Для `independent.csv` выберите пустой класс исходной v11 и непустой
   v13. Проверьте SHA-256 отсортированных ID с LF после каждого ключа.
   Все 685 уже входят в 3 617 строк RF-001–003. Пересечение с независимыми
   22 примерами RF-008 и 90 контролями класса пустое.
3. Для 576 строк сверьте Gene ID, таксон, accession и функцию по источнику
   строки. В манифесте сохранены запросы NCBI Datasets и хеши ответов.
   При отсутствии связи с accession по одному символу не переносите
   функцию. Учитывайте отрицательные аннотации. GO и автоматические
   описания служат контекстом. Повтор одной аннотации через другую базу
   не даёт независимого подтверждения. Для RefSeq не исключено пересечение
   первичных публикаций с источниками разработки.
4. Для остальных 109 строк три независимые AI-проверки получили идентичность
   и список исключённых ссылок без класса Gold. Сравните `review_verdict`
   с `verdict`. Четыре роли в дыхательной цепи оставлены на проверке.
   Контакт с субстратом или перенос электронов в составе комплекса
   не доказывает собственный катализ. У CHEMBL3708161 поддержка роли
   регуляторной субъединицы противоречит родителю Gold.

| Статус Gold | Роль совместима с классом | Недостаточно доказательств | Конфликт |
| --- | ---: | ---: | ---: |
| resolved | 167 | 446 | 0 |
| requires_review | 56 | 15 | 1 |

`SUPPORTED` относится только к проверенной роли. `HOLD` оставляет вопрос
открытым. Например, для CHEMBL4105913 PMID 29359565 уже использован
при разработке. Эти выводы не меняют статус утверждения или результат
отдельной проверки подкласса. Оценивать точность по этой таблице нельзя.

Для `operational.csv` ограничьте 10 714 результатов рабочего профиля
ключами Gold. В 690 заполнений входят все 685 и ещё пять записей.
31 отдельная смена класса совпала с RF-006 по ID, accession, таксону
и классу. Три добавления конкретного подкласса и две потери учитывайте
отдельно. Для 22 пользовательских предложений используйте `user22.csv`.
Ранее опубликованный `rf005a-proposals-22.csv` описывает другую выборку
из реестра происхождения без общих ID. Из семи пользовательских предложений
в расширении шесть входят в L2C и одно конфликтует с классом.

**NO-GO сохраняется.** Нет утверждения расширения человеком. Остались
нерешённые случаи, две потери в Gold и 16 в Silver относительно рабочего
профиля. Оба допуска записи требуют отдельной квалификации. При откате
отчёта сохраняйте исходные таблицы и профили неизменными.

### Квалификация L2C и проверка отката (RF-005b, #14537)

**Решение NO-GO.** В `reports/evidence/target-gold-v13/rf005b-qualification.json`
зафиксированы версии, хеши, ID запусков и таблиц. Используйте первичные
хеши из `rf004c-regression.json` и прежние контрольные метки RF-008.
Снимок Gold v13 остаётся исследовательской базой.

1. В отдельных копиях эталона для L2A, L2B и L2C сверьте хеш снимка.
   Обновите только `profile_sha256` и `rules_version`. Сравните все
   остальные поля с исходником. Первая попытка с прежней версией правил
   остановилась на входе. Не правьте решение рецензента или метки.
   Выполните shadow на 112 контрольных записях и
   `python -m scripts.engineering.qa iuphar-target-acceptance`.
   Сверьте хеши всех артефактов квитанции. Каждый из трёх PASS ограничен
   22 эталонами и 90 контролями класса. Общих ID с расширением нет.
2. Проверьте профиль при `require_acceptance=True` до записи и оба допуска
   через `validate_target_write_admission`. Рабочий профиль проходит.
   Версии L2 предназначены для исследования. Квитанция RF-008 не разрешает
   их запись. Хеш профиля после добавления квитанции также отличается.
   Не подменяйте зарегистрированную версию или хеш.
3. Выполните обе команды `qualify-target-subclasses` выше с отдельными
   корнями в `reports/local`. Для workflow используйте дату 2026-12-16,
   для composite 2026-12-06. Для L2C обе полные попытки workflow и одна
   попытка composite отклонены до создания целевых таблиц. Код выхода
   workflow равен 2, composite равен 82. Дальнейший enrich L2C запрещён.
4. Для исследования повторите полную команду из `full_runs.shadow`
   в двух пустых каталогах с копиями конфигурации, режимом shadow
   и контрактом записи 3.0.0. В каждом каталоге изолируйте корни configs,
   data, reports и archive. Сверьте каждую из 12 партий исходной Bronze,
   фактически записанные Delta и отдельные доказательства классификации.
   На входных полях прочитанной Gold повторите адаптер 3.7.0 по RF-004c
   в прямом порядке пакетами по 300 и в обратном по 173. Сравните
   по ID с предыдущим журналом, включая доказательства. Классификацию
   этого режима в Delta не записывают.
5. Для проверки восстановления используйте прежний профиль 005 с его
   действительной изолированной квитанцией. Повторите два полных workflow
   и один composite в новых каталогах. Все запуски 3.7.0 читают кэш целиком.
   Размер кэша Composite равен 1 000, пересечение с шестью новыми ID
   пустое. В этом режиме команда не добавляет лимит. Сверьте исходные
   объекты и повторное чтение по `chembl.target.target_id` в Silver и
   `target_id` в Gold. Сравните экспорт XLSX с указанными версиями Delta
   через `restore_xlsx_table`. Служебные поля вне экспорта проверьте
   напрямую в Delta.
6. На физических копиях четырёх пар таблиц выполните сценарии
   `target-v37-fresh-root` выше. В первом прервите переключение после
   `switching_config`, во втором проверьте обе пары после `switch-tables`.
   В обоих случаях выполните rollback и сравните корни, ID, версии, схемы,
   строки и хеши файлов. Проверка охватывает исходную конфигурацию RF-006
   и восстановленный 005. Для отклонённого L2C переключения не было.

Из 11 055 входных записей 341 попала в карантин по прежним причинам,
10 714 сохранены в Silver. Для CHEMBL1075067 сравните 65 536 сохранённых
байт с префиксом полной строки Bronze. Карантинная копия обрезана.
Контракт отфильтровал 1 572 строки до Gold. Состав контрольных 9 142
мишеней сохранён. Исторических строк в сравниваемых снимках нет.

| Результат по 9 142 ID | Конкретный подкласс | Пусто | Общая метка | Unresolved |
| --- | ---: | ---: | ---: | ---: |
| Gold v13 и восстановленный 005 в Delta | 5 525 | 2 867 | 272 | 478 |
| Проекция L2C на данных двух shadow | 5 531 | 2 862 | 272 | 477 |

До устранения замечаний RF-004c и RF-005a и допуска обоих процессов записи
не включайте эти шесть предложений в производственный результат. При
изменении версии повторите всю квалификацию, включая независимые примеры
новых решений, обе физические записи и повторное чтение.

### RF-005c. Итог расширения подклассов на Gold v13

**BLOCKED по цели 90%. Для L2C оба процесса записи получили NO-GO.**
Исследование #14519 завершено с ограничениями. Исчерпание методов
не установлено. Ни одна производственная таблица не менялась.

[Итоговый протокол](../../../reports/evidence/target-gold-v13/rf005c-coverage.json)
содержит хеши исходных журналов, версии профилей и таблиц, пересечения,
матрицы переходов и результаты по классам и методам.
В [реестре остатка](../../../reports/evidence/target-gold-v13/rf005c-remaining.csv)
найдите `target_id`. По полю `reason_id` прочитайте ограничение в
`remaining.reasons` протокола. По `packet` откройте соответствующий
`packets[packet].ledger` и найдите тот же ID для проверки источников,
контраргументов и авторства. Для трёх `HOLD_SCOPE_RF002E` применено
последующее ограничение RF-002e по узлу BCL3. В `proposed_only` указана
только гипотеза. Пустой родитель обозначен `NULL` только в отчёте.

#### Расчёт на контрольном составе

Сверены архив и 59 его контрольных сумм, исходный реестр и 13 непересекающихся
журналов по хешам из эпика. После повторного чтения Silver v24, Gold v13
и двух пар восстановленных таблиц 005 совпали ключи, идентичность мишеней
и решения. Для сравнения исключены только хеши профиля в двух полях.
На каждой актуальной строке Gold проверяйте допустимость подклассов
по контракту. Учитывайте ID один раз, если есть конкретная метка.
Исключите пустые списки, общую метку `Other protein targets` и префикс
`Unresolved`. Поле `target_subgroup` опционально.

| Этап | Конкретных | Пропуски | Прирост к 005 | До 8 228 |
| --- | ---: | ---: | ---: | ---: |
| Gold v13, 005 | 5 525 | 3 617 | 0 | 2 703 |
| Проекция L2A | 5 526 | 3 616 | 1 | 2 702 |
| Проекция L2B | 5 530 | 3 612 | 5 | 2 698 |
| Совместная проекция L2C | 5 531 | 3 611 | 6 | 2 697 |
| Восстановление 005, запись 1 | 5 525 | 3 617 | 0 | 2 703 |
| Восстановление 005, запись 2 | 5 525 | 3 617 | 0 | 2 703 |

На прочитанной Gold выполнено `10 × 5525 = 55250 < 82278 = 9 × 9142`.
Покрытие 60,44%, фактический прирост 0 п.п. В обеих матрицах Delta все
9 142 перехода лежат на диагонали. В L2C пять пустых списков и одно
нерешённое значение получили конкретную метку. L2A и L2B проверялись
отдельно относительно 005. Их объединение даёт 60,50% только в проекции.
Потерь и замен конкретных решений относительно v13 нет. Сравнение с
рабочим профилем имеет другую базу и сохраняет замечания RF-005a.

| Родитель | Всего | Конкретных в v13 и обеих записях | Пропуски | Предложения | Из них в L2C |
| --- | ---: | ---: | ---: | ---: | ---: |
| Enzyme | 4 184 | 3 755 | 429 | 24 | 1 |
| Ion Channel | 437 | 344 | 93 | 4 | 0 |
| Other Protein Target | 2 648 | 0 | 2 648 | 501 | 5 |
| Receptor | 1 413 | 1 058 | 355 | 44 | 0 |
| Transporter | 417 | 368 | 49 | 21 | 0 |
| Без класса | 43 | 0 | 43 | 0 | 0 |

#### Решения и условия возобновления

У 3 013 ID решение отложено, у семи исключено сопоставление по имени,
у трёх отклонена конкретная гипотеза. Из 594 предложений шесть проверены
в L2C по ранее согласованным парам, для 588 нет индивидуального утверждения.
Даже если подтвердить все 594, получится 6 119, до цели останется 2 109.
Это оценка границы текущего списка. Перенос по одному имени или ортологии
не применялся. Из 22 предложений пользователя девять расходятся с родителем.
Одобрение словаря не даёт согласия на назначения всем его кандидатам.

В Gold 247 ID с признаками конфликта, из них 98 в остатке.
Отдельно зарегистрированы 103 неоднозначных сопоставления и 55 замечаний
рецензии, включая 32 случая `PARENT_HOLD`. Точные критерии приведены
в `conflict_predicates`. Множества пересекаются. В `screens` показаны
144 пересечения 12 диагностических выборок внутри остатка. Прирост
по этим сигналам суммировать нельзя. Принятых конфликтов нет.

1. Для нового пакета нужны первичные доказательства по точной форме, роли
   и таксону, решение по родителю и отдельная проверка каждого назначения.
   Сохраните отклонённые гипотезы до появления новых сведений. Возвращайте
   подтверждённые пакеты в RF-004 с независимыми контролями.
2. Разрешите замечания RF-005a по 685 добавленным классам и двум потерям
   подклассов Gold относительно рабочего профиля. Разберите три ошибки
   согласованности доказательств EC и отсутствие компонентных входов
   Composite для шести решений RF-004c. Контроли RF-008 не покрывают
   расширение. В использованном кэше Composite нет этих шести ID.
3. Повторите RF-005b после отдельного допуска профиля к обоим процессам
   записи. Полная запись L2C и её повторное чтение сейчас недоступны.
   После двух изолированных прогонов повторно проверьте матрицы, выгрузки
   и откат. До этого сохраните рабочий профиль без изменений.

Тесты `test_rf005c_coverage.py` проверяют опубликованные хеши, причины
по каждому ID, состав групп, границу 90%, матрицы и разделение проекций
и записей. Для воспроизведения физической проверки нужны исходные
Delta и локальные материалы RF-005b.

### RF-114. Решение о квалификации L2D (#14629, #14781)

**Квалификация `BLOCKED`, выпуск `NO-GO`, переключение `NOT_ENABLED`.**
Срез от 20 декабря 2026 года, 16:47 UTC. Для кандидата L2D пока нет
утверждённого независимого эталона, полного кэша Composite и доказательств
чтения четырёх таблиц на одной сборке. Оставьте рабочий профиль и таблицы
без изменений.

Редакция 04 [программы #14629](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14629)
и реестр #14780 сверены на `4ab191522edd26e9a449bdcb7b8e7acc5fef057d`.
В `reports/evidence/14780/registry.csv` 49 уникальных задач с меткой
`target-class`. На момент сверки в GitHub 29 открыты, 20 закрыты.
Распределение по приоритетам P0/P1/P2 составляет 20/27/2. В 18 задач L2D
входят сама #14629 и ровно 17 входов ниже. Остальные задачи относятся
к L3A (9), L3B (10), покрытию (1) и дополнительным проверкам (11).
При повторной сверке сопоставляйте номера по таблице. Диапазон номеров
из строки #14629 содержит и посторонние задачи.

#### Прямые входы решения

В столбце GitHub указано состояние карточки. Для допуска проверяйте
результат именно для выбранного профиля, версии контракта и попытки.
В журнале указывайте источник, получателя, версию, хеш, подтверждение
либо причину отказа и условие повторной проверки.

| Задача | GitHub | Проверенный результат и условие продолжения |
| --- | --- | --- |
| [#14633](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14633) | closed | RF-100 подтверждает состав ChEMBL 37. Кэш Composite содержит только 1 000 исходных строк. Для полного Silver из 10 714 строк устраните пропуски, включая 9 880 ключей компонентов и 9 714 ключей idmapping. |
| [#14615](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14615) | closed | Примите 979 уникальных согласований как вход. Для каждого отдельно проверьте применимость и разрешение на запись. |
| [#14616](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14616) | closed | В итоговом поле `verdict` RF-005a.2 у 685 ID получено 223 `SUPPORTED`, 461 `HOLD`, 1 `CONFLICT`. Исключите автоматический перенос спорных решений. |
| [#14634](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14634) | open | Подготовлены 1 536 пустых карточек. До независимой разметки и утверждения эталона передача в #14617 закрыта. |
| [#14617](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14617) | open | Для адресного заполнения подтвердите строгую идентичность, допустимость родителя и прежнее состояние. До этого сохраните прежнюю запись. |
| [#14618](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14618) | open | Из девяти отказов EC в Silver три относятся к Gold и шесть вне знаменателя. Восстановите контекст и сверяйте основания повторно в Composite. |
| [#14635](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14635) | open | Для пяти родительских классов проверьте совместимость всех подклассов и отклонение подмен на каждом пути. |
| [#14636](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14636) | closed | RF-117 выбрал пару Target 3.7.0 / Composite Gold 1.7.0. Решение `BLOCKED`. Для шести L2C нужны потерянные поля и повторная проверка источников, для четырёх случаев `channel_priority` нужна согласованная семантика. |
| [#14619](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14619) | open | Требуются решения по всем 496 Other Protein Target. Исследовательский список #14682 учитывайте отдельно. |
| [#14620](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14620) | open | Для 86 GPCR повторите контроль подмен после #14635 и подтвердите применимость каждого решения. |
| [#14621](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14621) | open | Для 366 ферментов проверьте форму и активность компонента. Устранение отказов EC учитывайте отдельно. |
| [#14622](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14622) | closed | В RF-107 у 21 переносчика и четырёх каналов стоит `ACCEPT_LOCAL`. До включения проверьте версию графа #14686 и применимость к сборке. |
| [#14624](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14624) | open | Соберите неизменяемый кандидат по проверенным пакетам и контрактам. Зафиксируйте его хеш отдельно от рабочего профиля. |
| [#14625](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14625) | open | Сопоставьте 9 142 полных ключа с исходным снимком. Любая необъяснённая потеря защищённого назначения исключает выпуск. |
| [#14626](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14626) | open | На одной сборке получите раздельные результаты RF-008 и независимой проверки полного множества подклассов. |
| [#14627](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14627) | open | Проведите по две полные попытки каждого процесса с чтением Silver и Gold. Сверьте ключи, сводку #14685 и основания решений. |
| [#14628](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14628) | closed | RF-113 подтвердил лабораторные допуски и откат прежнего профиля. Повторите обе проверки записи и обе репетиции на версии кандидата из #14627. |

#### Проверка без подписанного протокола A

По [решению владельца от 20 декабря](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14629#issuecomment-7890569303)
подписанного протокола A не будет. Для технической проверки состава
используйте сохранённую расшифровку приложения A из #14721 и контрольные
суммы #14650. Сверьте уникальность и точное множество ID, включая
отрицательную пробу с заменой одного ID при сохранённом размере.
Хешируйте отсортированные строки UTF-8 с LF после каждого ID.

- Все 254 ID входят в Gold v13. SHA-256 списка
  `6a4df5ffd2b51a0d0bb6c9438038ff41063f369443fc76dce3f9037a070d1390`.
  Среди них 67 предложений смены родителя, 158 предложений подкласса,
  11 аннотаций активности и 18 случаев дополнительной проверки.
  Для 67 ID проверьте хеш из раздела TC-RF-203.
- В #14625 используйте 254 ключа без ответов. Для #14635 выберите по
  исходному классу Gold 83 канала и 20 рецепторов. Из 39 совпадений
  со слепыми карточками 32 относятся к группе 685 и семь к внешним
  контролям. С реестром 979 совпадений нет. Пересечение с 112 ID RF-008
  составляет 16. Таблицу соответствий хранит координатор.
- Отдельно фиксируйте неполноту исходной идентичности. По расшифровке
  нельзя подтвердить форму, компонент, accession и весь состав исходных
  1 857 строк. Без полного ключа и согласований ADR-067 сохраняйте
  назначение без прироста. Приложение A не расширяет пакет L2D.
- Состав пустых карточек равен 979 + 685 − 228 + 100 = 1 536.
  Рецензенту выдайте только проверенный `reviewer-v2.zip`.
  Для каждого ID в #14810 нужны независимое заключение с первоисточником
  либо мотивированное воздержание. Пустая форма остаётся без оценки.
  В #14811 проверьте раскрытие ответов, полномочия, зависимость источников
  и разногласия. До раскрытия прогнозов зафиксируйте правило оценки,
  утверждение эталона человеком, версию, дату и хеш. Разработчикам
  передайте только подтверждение заморозки, хеш, схему и слепые входы.

#### Что считать результатом

1. Ведите одну запись на каждый из 979 ID с исходом, причиной и признаком
   фактической записи. Отдельно свяжите попытки, слой, версию Delta и
   полный ключ. Устраните дубли до подсчёта. Отличайте отсутствие чтения
   от отсутствия назначения в прочитанной строке. Полнота разбора всех
   979 пока не подтверждена.
2. В Gold v13 для 005 есть 5 525 конкретных подклассов на 9 142 ID.
   Проекция L2C даёт 5 531. Её шесть совпадений уже входят в 979.
   Остальные 496 + 86 + 366 + 21 + 4 = 973 дают расчётную верхнюю
   границу 6 504 при сохранении остальных результатов. Фактический
   прирост L2D установите по повторному чтению обеих Gold.
   Цель #14669 равна 8 228 из 9 142. От исходной Gold до неё 2 703 ID.
   Достижение 90 % не является условием выпуска L2D.
3. В журнале `gate-checks-v4.csv` разделите обязательные, промежуточные
   и условные входы. Для включённых изменений привяжите версии #14676
   и #14677, а для исправленного каталога #14678 и #14686. Для остальных
   укажите обоснование неприменимости. Не включайте неподтверждённые
   изменения L3A и L3B. Им нужны отдельные решения #14657 и #14667.
   Если включена ось активации, обязателен результат #14663.
4. На каждом обязательном пути требуйте ноль ложных допусков из 193
   содержательных подмен (86 + 4 и 83 + 20). Сверяйте `scenario_id`,
   попытку, ключ, хеши исходника и копии, мутацию и причину отказа.
   Если метка уже разрешена, подменяйте основание. Неизменённая копия
   служит положительным контролем. Ведите 883 иных случая и массовую
   проверку на 3 894 копиях отдельно.
5. Для `GO` требуйте все применимые результаты по одному кандидату,
   подтверждённые изменения, отсутствие ложных допусков и необъяснённых
   расхождений. Подтвердите раздельный допуск `chembl_target` и
   `composite_target`. По одному манифесту четырёх таблиц сверьте
   чтение двух попыток каждого процесса с двумя независимыми журналами
   возврата RF-113 после `switching_config` и после `switch-tables`.
   Для каждой таблицы проверьте корень, Delta ID, версию, историю,
   состав ключей, хеши, официальные поля и восстановление прежнего
   профиля. До отдельного решения владельца не переключайте производство.
   После переключения контролируйте изменения по #14679.

#### Контрольные сценарии для сводки

| Условие | Ожидаемое решение |
| --- | --- |
| Все 979 разобраны, подтверждена лишь часть, остальные имеют `HOLD` | Разбор полный, расширение `PARTIAL`. В числитель входят только подтверждённые пары. |
| Недоступен обязательный вход, кэш неполон или нет чтения хотя бы одного слоя | Квалификация `BLOCKED`, выпуск `NO-GO`. Укажите недостающие ключи и шаг возобновления. |
| Выполненная проверка провалилась, пропущена подмена или потерян подкласс | Квалификация `FAIL`, выпуск `NO-GO`. Устраните причину и повторите проверку. |
| Известно только 6 504 по расчёту либо получен только PASS RF-008 | Фактический результат L2D не подтверждён. Сохраните `BLOCKED` и `NO-GO`. |
| Повторно прочитана та же версия той же попытки | Итог по ID не меняется. Второй независимый прогон ещё требуется. |
| Воспроизведены все 979 пар, квалификация успешна, отдельного решения владельца нет | Расширение `SUCCESS`, технический `GO`, переключение `NOT_ENABLED`. |

#### Воспроизведение среза

Из корня репозитория проверьте SHA-256 исходных файлов на указанном
коммите. Для `registry.csv` и журналов #14628 сверяйте также `SHA256SUMS`
в соответствующих каталогах. При изменении входа заведите новый срез.

| Файл | SHA-256 |
| --- | --- |
| `reports/evidence/14780/registry.csv` | `b31d5dc46a14feb5c597da51a476ea1ce43dcaca8ab1659c3ab58282ed201333` |
| `reports/evidence/target-gold-v13/rf005c-coverage.json` | `ecdf961f74a4d45fcc0b5d9536bc9a3e3afd0df75866721d7108929517cb56f8` |
| `reports/evidence/target-gold-v13/rf100-readiness.json` | `390b31dca1393316f9da830a90e0f30cb1c6a2052bb1099e3d07cb4cf0188855` |
| `reports/evidence/target-gold-v13/rf117-contract-compatibility.json` | `12eab4e510891b1997fff61eb4750e7ca383842993802b33a9b94d04ea193ae4` |
| `configs/reference/iuphar/operational-admission.json` | `9a174d707a658f29c61aeca72ab526b7dbc50104b4f158486c27759105306014` |

Проверяйте лабораторные результаты по `reports/evidence/14628/owner-decision-draft.json`.
Лабораторный профиль `profile-gold-family-v3.1.json` с хешем `769fa794f0b2…` использует
правила `local-rules-2026.11.23`, контракт классификации `3.1.0` и
снимок `2dcfde4b7790…`. Список разрешённых к выпуску версий L2D пока пуст.

```bash
python -m scripts.ops rf100-cache-readiness verify-published
python -m pytest tests/unit/iuphar_target_class/test_rf005c_coverage.py tests/unit/iuphar_target_class/test_rf100_readiness.py tests/unit/scripts/ops/test_rf117_contract_matrix.py tests/unit/domain/normalization/test_rf107_transporter_ion_channel.py
```

Эти проверки воспроизводят сохранённые свидетельства и проверки контрактов.
Для решения по новой сборке нужны собственные прогоны и чтение Delta.

### RF-100: фиксация выборки и полнота кэша Composite (#14633)

**18 декабря 2026 года.** Перед L2D разделите готовность Target (ChEMBL 37)
и полноту зависимостей Composite. Манифест ChEMBL передаётся в #14618,
#14625, #14634, #14636, #14649 и #14650 независимо от Composite.
Согласованный снимок для проверки сводки — в #14685. Готовность Target и
полноту Composite передайте раздельно в #14627.

Контракт 3.7.0 читает выбранный кэш целиком; объём кэша ограничен его
ключами. Две отметки готовности принимаются раздельно. Для каждого
обогащения сохраняйте хеш входных ключей, ответы и причины пропуска.
Каталог попыток готовьте без записи в Delta. Разведите 10 702 первичных
ключа `primary_component_id` и 10 704 уникальных компонента (+2 у
`CHEMBL3390824` с тремя accession). Разницы ключей проверяйте в обе
стороны до подстановки пустых ответов. Перед Composite необъяснённых
пропусков по каждой зависимости должно быть ноль.

Публичные артефакты:

| Файл | Назначение |
| --- | --- |
| `reports/evidence/target-gold-v13/rf100-readiness.json` | Раздельные статусы Target / Composite, негативные пробы |
| `reports/evidence/target-gold-v13/rf100-bronze-manifest.csv` | 12 партий Bronze 2026-12-16 и SHA-256 |
| `reports/evidence/target-gold-v13/rf100-layer-diff.csv` | Переходы 11 055 → 10 714 → 9 142 |
| `reports/evidence/target-gold-v13/rf100-cache-coverage.json` | Покрытие зависимостей и BLOCKED архива 2026-12-06 |
| `reports/evidence/target-gold-v13/rf100-missing-cache-keys.csv` | 9 714 idmapping; 9 880 из 10 702 primary; баланс 10 704 unique |
| `reports/evidence/target-gold-v13/rf100-composite-keys.csv` | Сводные множества ключей и дайджесты |
| `reports/evidence/target-gold-v13/rf100-sample-control.csv` | 6 L2C + 9 EC (3 в Gold, 6 вне знаменателя) |

Диагностика Flow A: Target/ChEMBL = READY, полный Composite = BLOCKED.
Архив Composite от 2026-12-06 покрывает только 1 000 seed (AUD-012).
Число внешних совпадений само по себе не является критерием полноты.
Для каждого применимого ключа нужен конечный исход: `found`,
`confirmed_absent`, `not_applicable`, `error` или `not_requested`.

**Положительный сценарий.** Подтверждённый ответ без совпадения сохраняет
исходный ключ.
**Отрицательный сценарий.** Удалить одну из 12 партий либо оставить кэш
на 1 000 ключей.

Смешение кэшей разных дат запрещено. Баланс
`11 055 − 341 = 10 714` и `10 714 − 1 326 − 245 − 1 = 9 142` должен
воспроизводиться.

Предварительная проверка:

```powershell
python -m scripts.ops rf100-cache-readiness verify-published
python -m scripts.ops rf100-cache-readiness prepare-attempts --root reports/local/l2-rf100-<UTC>
python -m scripts.ops rf100-cache-readiness evaluate-inventory `
  --inventory reports/local/l2-rf100-<UTC>/inventory.json `
  --out reports/local/l2-rf100-<UTC>/readiness.json
```

Четыре каталога попыток: `attempt-chembl-1`, `attempt-chembl-2`,
`attempt-composite-1`, `attempt-composite-2` (без записи в Delta). Тест
`tests/unit/iuphar_target_class/test_rf100_readiness.py` закрепляет
арифметику слоёв, пины Bronze, баланс 10702/10704, контроль выборки и
отказ ограниченного кэша до записи. Полные списки недостающих ключей
остаются в локальном комплекте `l2-14615-14636-20261218T1051Z`.

### L3A. Правила исправления классов и подклассов (TC-RF-203, #14651)

Принято [ADR-067](../../02-architecture/decisions/ADR-067-controlled-target-class-correction.md).
Исполняемая матрица —
`bioetl.domain.normalization.target_classification_correction`
(`rules_version = tc-rf-203-correction-1.0.0`). Сценарии приёмки —
[notes/TC-RF-203-correction-acceptance-scenarios.md](../../02-architecture/decisions/notes/TC-RF-203-correction-acceptance-scenarios.md).

| Профиль | Разрешено | Запрещено |
| --- | --- | --- |
| L2D | только `FILL_MISSING` при пустом прежнем назначении | любая коррекция существующего класса или подкласса |
| L3A | `FILL_MISSING`, `CORRECT_PARENT`, `CORRECT_SUBCLASS`, `REFINE_FAMILY`, `ANNOTATE_ROLE`, `ANNOTATE_ACTIVITY` при ролях, предусловиях и `supersedes` из ADR-067 | неизвестные операции, циклы `supersedes`, `HOLD`/`REJECT`, мутация официальных полей IUPHAR |

`HOLD` и `REJECT` — статусы проверки, не операции. Совпадение кандидата с
запечатанной проекцией (`matches_candidate`) само по себе не разрешает
исправление назначенного родителя. Смена родителя и зависимых подклассов —
одна атомарная операция; при несовместимости сохраняется прежнее решение
(`CONFLICT_HOLD`). Исторические снимки неизменны. Параллельный классификатор
не вводится.

Категория `OFFICIAL_PARENT_MISMATCH` фиксирует 28 из 67 предложений смены
родителя, расходящихся с официальным `iuphar_class`. Контракт категории —
`configs/reference/iuphar/l3a-correction/official-parent-mismatch-category.json`
(хеш 67 ключей `a98316035a89501b9cc5c970030d7db7c10315986c958509540a928ea5fb86e9`).
Для проверки состава #14652 используйте расшифровку приложения A по RF-114. Для коррекции нужен полный ключ по ADR-067.
Ни один локальный вывод не изменяет официальную аннотацию IUPHAR.

Правила адресной повторной проверки передаются в #14676 и #14677.
Производственное переключение писателей требует отдельного решения
владельца после квалификации L3A (#14657).

### RF-117. Матрица контрактов, полный режим и откат (#14636)

**Решение BLOCKED для L2D (#14624).** Пара `3.7.0` / `1.7.0` остаётся
штатной парой без `--limit` для `qualify-target-subclasses`. Миграция
номеров контракта не требуется. Изолированная квалификация не выдаёт
производственный допуск. Сборка L2D остаётся BLOCKED, пока сокращённая
строка Composite не восстановит семь DETAIL-полей и входы формы/компонента
для шести L2C без самопроверки метки.

Машинный отчёт:
[rf117-contract-compatibility.json](../../../reports/evidence/target-gold-v13/rf117-contract-compatibility.json).

Различайте поверхности:

| Поверхность | Версия | Смысл |
| --- | --- | --- |
| Физический контракт Target | `3.6.0` / `3.7.0` / `4.0.0` | таблица Silver/Gold ChEMBL |
| Composite Gold | `1.6.0` / `1.7.0` / `2.0.0` | физическая пара Composite |
| YAML Composite | `1.3.0` | версия конфигурации, не Gold |
| Профиль IUPHAR / квитанция RF-008 | digest + receipt | допуск записи |

#### Командная матрица

Штатный генератор `_qualification_command` строит шесть сочетаний.
Неизвестная физическая версия отклоняется в `workflow` и `composite`.

| Пара | Режим | `--limit` | Назначение |
| --- | --- | ---: | --- |
| `3.6.0` / `1.6.0` | workflow | 1000 | ограниченный исторический прогон |
| `3.6.0` / `1.6.0` | composite | 1000 | ограниченный исторический прогон |
| `3.7.0` / `1.7.0` | workflow | нет | полный выбранный кэш |
| `3.7.0` / `1.7.0` | composite | нет | полный выбранный кэш |
| `4.0.0` / `2.0.0` | workflow | 1000 | ограниченный исторический прогон |
| `4.0.0` / `2.0.0` | composite | 1000 | ограниченный исторический прогон |

Отсутствие `--limit` не доказывает полноту входного кэша. Полноту
подтверждает #14633. Команды `3.6.0` и `4.0.0` не используют для полной
квалификации. Полные запуски и репетиции выпуска — #14627 и #14628.

#### Поля и чтение доказательств

На Target `3.7.0` доступны DETAIL-поля, включая `conflict_codes` и
`local_subclasses`, а также форма/компонент. На Composite Gold
`1.6.0` / `1.7.0` / `2.0.0` при проекции в accepted отбрасываются:

- семь DETAIL: `iuphar_type_raw`, `iuphar_source_completeness`,
  `local_status`, `local_subclasses`, `local_rule_ids`, `conflict_codes`,
  `classification_evidence_refs`
- форма/компонент: `primary_component_id`, `component_*`, `target_components`

Шесть L2C (`CHEMBL1250349`, `CHEMBL2311237`, `CHEMBL4105913`,
`CHEMBL4630804`, `CHEMBL4680035`, `CHEMBL5045`) не воспроизводятся из
сокращённых колонок Composite. Перечень потребителей и миграции полей —
#14666.

Для `CHEMBL1250412`, `CHEMBL1628470`, `CHEMBL3714706`, `CHEMBL3721309`
Target допускает `effective_source=channel_priority`, а Composite Pandera
`isin` это значение отвергает. Семантика канала должна совпадать в обеих
схемах до снятия BLOCKED.

Предикат семейства v4 принимает `iuphar_annotation_status` только
`complete` и `partial`; статус `available` новую ветвь не открывает.

#### Откат

Для пары `3.7.0` / `1.7.0`:

```bash
python -m scripts.ops target-v37-fresh-root matrix
python -m scripts.ops target-v37-fresh-root baseline --release-id RELEASE_ID \
  --config-root /absolute/legacy/configs --data-root /absolute/legacy/data \
  --output /absolute/checkout/reports/local/v37-baseline/legacy.json
```

Откат возвращает конфигурацию и все четыре таблицы (Silver/Gold ×
chembl/composite) к предыдущему корню. Для `3.6.0` / `1.6.0` и
`4.0.0` / `2.0.0` сначала подтвердите поддержку версий отдельным
средством переключения; `target-v37-fresh-root` их не валидирует.
`operational-admission.json` в RF-117 не создаётся.

**Дополнение RF-117 от 2026-12-23 (#15159).** При повторном полном
изолированном расчёте прежней пары все пять зависимостей Composite и Silver
завершились. Строгая проверка Gold `1.7.0` отклонила четыре строки
`CHEMBL1250412`, `CHEMBL1628470`, `CHEMBL3714706`, `CHEMBL3721309`
с источником `channel_priority`; Gold не был записан. Во всех четырёх
строках сохранились `effective_class = Ion Channel` и
`decision_status = requires_review`. Это фактическое наблюдение и
согласованное владельцем исключение `BLOCKED` для legacy Gold на тех же
входных данных. Исходный отчёт RF-117 и ограничения `1.7.0` сохраняются.

Только Composite Gold `2.0.0` принимает `channel_priority`. Полное
повторное вычисление канонического правила `ion_channel_over_enzyme`
проверяет исходные свидетельства и сохраняет их ID, классы и привязку к
строке в `target_subclass_evidence.channel_priority` до фиксации решения.
При чтении компактного Gold проверяются принадлежность свидетельства,
исходные поля решения и обычные ограничения подкласса и EC. Новые
подтверждённые случаи проходят те же проверки. Остальные критерии #15159,
включая полный расчёт кандидата, физическое чтение, независимую приёмку и
откат четырёх проверенных указателей, сохраняются.


Тесты: `tests/unit/scripts/ops/test_rf117_contract_matrix.py`,
`tests/unit/scripts/ops/test_target_subclass_qualification.py`.


### Контроль чтения Target (#14865)

После публикации доказательств standalone Target вызовите
`observe_target_readback(baseline=accepted, attempt=current)` из
`scripts.ops.target_classification_contour`. Для каждой из двух попыток передайте
`TargetReadback` с хранилищем доказательств, `run_id`, `attempt_id`, ссылкой из
`finalize_run`, хешем `seal_attempt` и двумя `TargetDeltaPin(table_id, version)`
из квитанций записи Silver и Gold. Принятую базу выбирает оператор.

Сопоставление проверяет завершение публикации через `inspect_run`, открывает
версии Delta из квитанций и сверяет метаданные физической записи с попыткой.
Журнал содержит хеши профиля, снимка источника, входных ID и прочитанных
проекций. Сохраните его отдельно от шести файлов `render_batch`. В `changes`
раздельно показаны отличия каждой таблицы от базы и отличия Gold от Silver
текущей попытки. Пустой подтверждённый набор имеет ноль текущих строк.
При отсутствии входа, недоступности версии, расхождении ID или незавершённой
публикации оценка недоступна. Не заменяйте снимок более новой версией.

Тест использует две синтетические строки проекции Target 3.7.0.
SHA-256 исходного массива `_target_rows()` в компактном JSON с сортировкой ключей
равен `e3c4c2ba87d21e34fc7f1e9e2503da3e90b6f5661e40b7c68d71983566bb107f`.
Во временных таблицах версия 0 задаёт базу, версия 1 содержит подмены, версия 2
возвращает исходные строки. Проверка версии 1 после записи версии 2 должна
повторить результат по обоим ID.

| Синтетический ID | Ожидаемый результат наблюдения в Silver и Gold |
| --- | --- |
| CHEMBL1 | Выявлены смена Enzyme на Receptor и потеря Transferase при сохранении Kinase |
| CHEMBL2 | Выявлены смена Receptor на Enzyme, подмена источника и потеря ссылок на доказательства |

Для повтора запустите `python -m pytest tests/unit/scripts/ops/test_target_classification_contour.py`.
Отключение наблюдения означает пропуск вызова. Отчёт не изменяет таблицы,
профиль и принятую базу.


### Контроль чтения Composite Target (#14866)

Для наблюдения за проекциями Composite Silver 3.7.0 и Gold 1.7.0 вызовите
`observe_composite_readback(baseline=accepted, attempt=current, target=seed)`
из того же модуля. Передайте три `TargetReadback`. Первые два относятся
к принятой базе и новой попытке Composite, третий к соответствующей
самостоятельной попытке Target. У Composite передавайте идентификатор
`composite_classification_run_id(run_id)` из журнала публикации.
Профиль и снимок классификатора у текущей попытки и Target должны совпадать.

Для каждой пары проверяются публикация, идентичность таблиц и запись
`commitInfo` в журнале закреплённой версии. У текущих строк Composite
проверяется версия проекции подклассов 1.1.0. Для Silver дополнительно
проверяются владелец классификации, соответствие опубликованных ID
текущим строкам и связь `content_hash` с `_target_classification_source_hash`.
Эта проверка не устанавливает подлинность исходной строки до объединения.

В `changes` сохраняются сравнения с базой по каждому слою, `silver_to_gold`
и две сверки с Target по `target_id`, `target_to_composite_silver` и
`target_to_composite_gold`. Между процессами допускаются разные `entity_id`.
`primary_component_id` и `classification_evidence_refs` проверяются в Silver.
Контракт Composite Gold их не включает. В обоих слоях учитывается
`target_subclass_evidence`. Изменение компонента или таксона фиксируется
отдельно от изменения класса. Отсутствие таблицы, версии или публикации
делает оценку недоступной. При подтверждённом пустом наборе журнал показывает
ноль строк. Отключение наблюдения означает пропуск вызова без записи в таблицы,
переключения профиля или продвижения базы.

Тест использует две синтетические проекции до привязки профиля и расчёта
хеша записи. Для проверки потери второй метки в тест добавлен искусственный
набор подклассов. Он не предназначен для допуска в Gold. SHA-256 компактного JSON с сортировкой ключей для
`_composite_rows()` равен
`72444e3996d601c1e73c94456277eee5968e228c4b0efa336dae405909210fc8`,
для `_composite_gold(_composite_rows())` равен
`ae2968cdf40abdc3e9bb469b14adb480820a9218842efe1b9f7eec21f0a5d10a`.
Хеш входа Target приведён выше. Для обеих таблиц Composite принятая
тестовая база имеет версию 0, подмены внесены в версию 1, исходные значения
восстановлены в версии 2. Чтение по квитанции версии 1 после версии 2
воспроизводит все отличия.

| Синтетический ID | Результат сравнения с базой и Target |
| --- | --- |
| CHEMBL1 | В версии 1 выявлены смена Enzyme на Receptor и потеря Transferase при сохранении Kinase |
| CHEMBL2 | В версии 1 выявлены смена Receptor на Enzyme, подмена источника, потеря доказательства подкласса в обоих слоях и потеря ссылок в Silver |

Версия 2 совпала с исходной проекцией по обоим ID. Остаток в тестовой
когорте равен нулю. Для повтора запустите
`python -m pytest tests/unit/scripts/ops/test_target_classification_contour.py -k test_composite`.


### Журнал изменений и паспорт контрольной когорты (#14867)

После записи обеих пар передайте в `classification_change_report` четыре
квитанции `TargetReadback`. Для каждого процесса укажите принятую оператором
базу и текущую попытку. Для сохранения журнала задайте новый путь вне таблиц
и каталогов доказательств. В примере вызова из Python используются уже полученные
квитанции и путь `output` типа `Path`.

```python
from scripts.ops.target_classification_contour import (
    classification_change_report,
    write_contour_report,
)

report = classification_change_report(
    target_baseline=target_base,
    target_attempt=target_run,
    composite_baseline=composite_base,
    composite_attempt=composite_run,
)
if report is not None:
    write_contour_report(report, output)
```

Журнал сохраняет физические ID и версии Delta, хеши публикаций, входов,
профилей, снимков и проекций. Число заполненных классов берётся отдельно из
`classification.json` ядра и запечатанной проекции адаптера. Число текущих
строк Silver и Gold определяется по обратному чтению. Для `input_sha256`
используются исходные поля `raw_fields` по `input_row_id`. Шесть артефактов
`render_batch` остаются на своих местах.

При статусе `observed` журнал содержит сравнения обоих процессов с базами,
слоёв друг с другом и общих полей Target и Composite. В `summary.telemetry`
входят только категории и числа. Одна причина для одного ID учитывается
по одному разу в каждом сравнении, где она обнаружена. Список `flagged`
содержит уникальные ID для проверки оператором. При статусе `unavailable`
используйте `scope` и `reason` для диагностики. Частичные итоги не выдаются.
Ни один статус не продвигает базу. Повторный вызов для тех же квитанций
возвращает тот же результат. Существующий файл защищён от перезаписи.
Параметр `enabled=False` отключает чтение и возвращает `None`.

Проверка двух синтетических ID воспроизводит паспорт
`reports/evidence/target-gold-v13/target-readback-14867-synthetic.json`.
Для повтора выполните
`python -m pytest tests/unit/scripts/ops/test_target_classification_contour.py -k classification_change_report`.
Тест создаёт четыре временные таблицы, записывает версии 0, 1 и 2,
затем сравнивает версию 1 с базой 0 и проверяет восстановленную версию 2.
Полный журнал сохраняется в `journal.json` в каталоге теста. Его ID таблиц
и хеши `seal_sha256` проверяются по квитанциям каждого запуска. Эти значения
зависят от временного каталога и UUID таблиц, поэтому в воспроизводимом
паспорте исключены. SHA-256 раздела `observation` в компактном JSON
с сортировкой ключей равен
`66b903ec70b2e4e81fab7719af16447ee1eefe74cfb33074b4b563800ced117c`.

| ID | Версия 1, отклонения от базы | Версия 2 |
| --- | --- | --- |
| CHEMBL1 | Обмен класса и потеря второй метки в обоих процессах | Совпадает с базой |
| CHEMBL2 | Обмен класса, подмена источника, потеря ссылок и дополнительная утрата доказательства подкласса в Composite | Совпадает с базой |

В восьми сравнениях выявлено 8 смен класса, 4 смены источника, 4 изменения
набора подклассов, 3 потери ссылок и 4 расхождения доказательства подкласса.
Проверены оба ID, остаток равен нулю. Контрольные подмены внесены в
тестовые строки после классификации. Паспорт не подтверждает биологическую
корректность, промышленный допуск, согласование миграций или настройку
оповещений. Итоговая приёмка #14679 имеет статус `NOT_RUN`.
Для неё нужны результаты #14627 и #14628 и отдельная сверка по реальным данным.

## RF-007. Входы 193 сценариев до классификации

В отдельном рабочем дереве квалификации подготовьте два разных каталога
попыток внутри `reports/local`. В каждой попытке укажите её собственный
Bronze с партиями ChEMBL Target из `reports/evidence/14807/batches.csv`.
Выполните захват отдельно для A (1.07) и B (1.08) перед классификацией.
Пример PowerShell для каталогов `A` и `B` в `reports/local/p6-15159` использует
тот же Python, что и квалификация.

```powershell
foreach ($attempt in @('A', 'B')) {
    $root = (Resolve-Path "reports/local/p6-15159/$attempt").Path
    python -m tests.unit.iuphar_target_class.rf007_business --bronze-root "$root/data/output/bronze" --output-root $root
    if ($LASTEXITCODE -ne 0) { throw "RF-007 capture failed: $attempt" }
}
```

Команда проверяет хеши реестров, сжатых и распакованных партий,
извлекает поля через `transform_pre_silver` и выполняет нормализацию
Target 4.0.0 до вызова обогащения. В новом подкаталоге `rf007` файл
`business.jsonl` содержит одну строку на исходный ID в порядке ключей
(UTF-8, LF). Файл `manifest.json` связывает сценарии с ID, партией,
номером строки с единицы, версией кода и хешами. Повторная запись
запрещена. Расхождение с закреплённым снимком #15351 требует проверки
источника и версии нормализации. Сверьте оба манифеста с паспортом 1.06.

Для проверки четырёх локальных путей задайте переменной процесса
`BIOETL_15159_BUSINESS_JSONL` путь к `rf007/business.jsonl` конкретной
попытки и выполните `python -m pytest tests/unit/iuphar_target_class/test_rf007_15159_prep.py::test_candidate_local_193_paths_when_business_jsonl_present`.
Проверяйте каждую попытку отдельно. Полнота входов, допуск оригиналов
и отклонение мутаций учитываются раздельно. При отказе оригинала
сохраните его статус для 2.15.
