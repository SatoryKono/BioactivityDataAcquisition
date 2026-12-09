______________________________________________________________________

Version: 1.0.0
Status: Added
Class: published
Owner: BioETL Team
Last verified: '2026-11-30'

______________________________________________________________________
# ADR-064: Extract repository engineering tools with a staged consumer cutover

**Date:** 2026-11-30
**Status:** Added
**Decision makers:** Repository owner
**Related:** ADR-005, ADR-014, ADR-042, ADR-056

## Context

The shared engineering utilities have consumers outside BioETL. File plan rev07 records seven inputs for RF-002. Their generic portions now ship in the standard-library-only `toolkit` distribution under `research_devkit`. The [engineering merge](https://github.com/SatoryKono/engineering/commit/c899398624f00b3bcd144f684388e1e8974a0d0b) and [source ledger](https://github.com/SatoryKono/engineering/blob/c899398624f00b3bcd144f684388e1e8974a0d0b/docs/architecture/rf002-provenance.json) identify the accepted code, source blobs and MIT notices. The consumer baseline is `c08a0b0fee46f4e2c4734b5707b68880ae5ecdc4`.

## Decision

Keep old BioETL module names and entry points until usage and rollback gates permit removal. Use a separately installed wheel in an explicitly selected engineering pilot. The current locked environment must work without an external toolkit. RF-007 owns the first coordinated change to dependency declarations and the root lock. The pilot environment builds from the accepted engineering revision and installs the resulting wheel directly. The selector uses the active interpreter’s import path. Pilot qualification applies to the isolated environment and the wheel digest recorded for that run. It must fail clearly if selected without its dependencies.

BioETL owns repository discovery, project-specific command registries and child-process PYTHONPATH, file-merger presets, entity names and external output authorization. CLI inputs remain confined to the selected root. A relative output remains confined; an explicit external absolute output is accepted only with the default project root. Generic context, platform detection, dispatch primitives, confined I/O and report preparation belong to engineering. Memory path canonicalization rejects lexical parent segments even when the resolved path stays inside the root. The consumer must preserve its public import.

Later stages transfer generic evidence verification, memory and agent utilities. Command authorization, CI producer identity, project graph, skill registry, local Fetch and application layers remain with BioETL. Production code must not import engineering-only tooling.

## Verification

Run the common path, platform, memory confinement and adapter tests in the current environment. In a second environment install the exact candidate wheel and exercise the existing names, command outcomes, subprocess arguments, context roots, staged report failure and canonicalization identity. Compare the root manifest and lock blobs and run `uv lock --check`. The complete release set and proof identity gates are checked before RF-007 cutover.

### Reproduce the RF-002 pilot

1. Install the hashed build requirements in `.github/tooling/rf002/build.txt` with `--require-hashes --only-binary=:all:`. Build `engineering/toolkit` at the engineering merge linked above with `python -m build --no-isolation`. Record the wheel SHA-256.
2. Create a fresh virtual environment, install that wheel by its local filename, verify the import, then install the hashed pytest environment from `.github/tooling/rf002/test.txt`. Keep the BioETL environment unchanged.
3. Set `BIOETL_RF002_TOOLKIT=1` before starting Python. Put this BioETL checkout and its `src` directory on the consumer's `PYTHONPATH`. Keep the engineering checkout off that path.
4. From an unrelated directory run pytest on `tests/unit/scripts/engineering/test_external_toolkit_context.py` and `tests/unit/scripts/engineering/common/` by absolute path. For the minimal pilot use `--noconftest -c` with an empty pytest configuration. Repeat the common and facade tests in BioETL's standard environment with the selector unset.

## Consequences and rollback

RF-002 temporarily retains the locked implementations. A caller can return to that path by leaving the pilot and using the existing lock. RF-007 requires the reviewed release set, consumer installation tests and a coordinated rollback pin. RF-010 requires two agreed releases and a search and execution check for remaining callers before removing any facade. Public publication requires a separate owner decision.
