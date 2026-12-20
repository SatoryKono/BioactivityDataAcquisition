______________________________________________________________________

Version: 1.0.0
Status: active
Class: published
Owner: BioETL Team
Reviewers:

- BioETL Team
  Priority: P2
Last verified: '2026-12-20'

______________________________________________________________________

# IUPHAR Ion-channel Gating (TC-RF-216)

Contract note for
[#14663](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14663).
This page records the optional ion-channel opening axis. It does not admit
production schema inclusion, rewrite official IUPHAR fields, or close the
issue while #14655, #14658, #14659 and #14660 remain open.

The classification runbook
[`iuphar-target-classification.md`](../../../05-operations/runbooks/iuphar-target-classification.md)
is left unchanged: after the RF-211 inventory merge it already exceeds the
documentation scan limit of 256000 bytes. This page holds the gating
dictionary, applicability HOLD table, negative examples and the
schema-exclusion decision. ADR-068 records logical `gating_mechanism` with
cardinality `0..1`. This contract keeps several conditioned mechanisms and
therefore stays excluded from the current schema until an owner decision
changes that cardinality.

## Dictionary

Dictionary version `tc-rf-216.gating.v1` lives in
[`target_ion_channel_gating.py`](../../../../src/bioetl/domain/normalization/target_ion_channel_gating.py).
The pinned 2026.3.1 applicability inventory is
[`ion_channel_gating.py`](../../../../src/iuphar_target_class/ion_channel_gating.py).

Opening stimuli on this axis: `voltage`, `extracellular_ligand`,
`intracellular_ligand`, `cyclic_nucleotide`, `calcium`, `sodium`, `proton`,
`lipid`, `mechanical`, `temperature`, `constitutive_leak`.

These dimensions stay off the axis: modulation, conductance, selectivity,
structural class, official subclass and family membership.

A proven assertion needs a `pore_forming` or `heteromer_component` role,
species, isoform, complex composition, observation and an applicable source.
Official labels `Voltage-gated ion channels`, `Ligand-gated ion channels` and
`Other ion channels` are not sources. Joint action of two stimuli stays one
assertion with `simultaneous=true`. Independent stimuli stay separate
assertions. An unknown mechanism stays `uncertain`. An auxiliary subunit does
not inherit pore gating.

Hierarchy checks use the IUPHAR/BPS channel guide DOI `10.1111/bph.16178`
(PMID `38123150`, PMCID `PMC11339754`). The open-access OAI record retrieved
on 2026-12-20 has SHA-256
`31207678f2ba3fcdd59855678df5dc7fbcde1ec50f3185c10782479bc04e3991`.
That guide places Kir, K2P, RyR and TRP on the official voltage-gated path
and states that those families are not voltage-gated. Official VGIC
membership therefore does not create a mandatory voltage stimulus. The same
guide text contains no `SCN7A`. `NaVi 2.1` in that guide is `NALCN`, which
is not a substitute for NaX.

The guide overviews are hierarchy and family context. They are not
per-form mechanism assignments. Kir includes constitutively active,
G-protein-activated and ATP-sensitive forms. TRP activation modes differ by
member. BK, SK and sodium-activated forms are not one mechanism. Individual
mechanisms still need primary observations with species, isoform, complex
composition and component role. Those primary sources are not present in
this repository for the required families. GtoPdb HTML and REST endpoints
returned a login page or HTTP 401 without an API key. No key was requested
or stored.

## Applicability on GtoPdb 2026.3.1

Family membership is recorded as context only. Per-form assignment stays
`HOLD` until TC-RF-208 (#14655) transfers proven mechanisms, component roles
and the 83-row registry.

| Key | Family ID | Official family type in the pinned snapshot | Assignment |
| --- | --- | --- | --- |
| K2P | 0079 | Ion Channel.Voltage-gated ion channel | HOLD |
| Kir | 0074 | Ion Channel.Voltage-gated ion channel | HOLD |
| CNG | 0071 | Ion Channel.Voltage-gated ion channel | HOLD |
| TRP | 0078 | Ion Channel.Voltage-gated ion channel | HOLD |
| BK | 0069 | Ion Channel.Voltage-gated ion channel | HOLD |
| RyR | 0125 | Ion Channel.Voltage-gated ion channel | HOLD |
| IP3R | 0123 | Ion Channel.Ligand-gated ion channel | HOLD |
| NaX | SCN7A absent | not replaced by NALCN family 0126 | HOLD |

Pinned inputs:

- `_IUPHAR_family.csv` SHA-256 `3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3`
- `_IUPHAR_target.csv` SHA-256 `4756ff664c195aa5b54031d4403fe8eed8a144abfe9a6c3882978d1ec445b440`

## Negative examples

- A VGIC or LGIC label without functional data leaves the mechanism empty and
  `uncertain`.
- Placement of Kir, K2P, RyR or TRP under the official VGIC path does not
  assign `voltage`.
- Family membership alone does not assign a mechanism. The guide overview of
  a family is not a per-form primary source.
- `modulation`, `conductance` or `selectivity` cannot be stored as a gating
  stimulus.
- A proven pore mechanism cannot transfer onto an auxiliary subunit.
- `SCN7A` / NaX is absent from the pinned target CSV and is not replaced by
  `NALCN`.

Synthetic controls compare the same stimuli A=`voltage` and B=`calcium` on one
polymodal form. One control requires simultaneous A and B and stores one joint
assertion. The other control lets each stimulus open the channel and stores
two independent assertions. Rereading either control in reverse input order
keeps the same assertion set.

## Schema inclusion

Decision: exclude. Gold physical schemas stay unchanged. The local inventory
records `axis_present=false`. Historical records remain readable without the
axis. Changing only this dimension does not increase specific-subclass
coverage. Qualification of a profile without the axis does not require this
result and does not require a build with the axis on.

When a later owner decision enables the axis, evidence is mandatory for every
value, and #14664, #14666 and #14667 receive the dictionary version, hash,
applicability and negative controls. Production enablement needs that separate
owner decision after #14655, #14658, #14659 and #14660. `target_subgroup`
remains optional.

```bash
python -m iuphar_target_class.ion_channel_gating --check
pytest tests/unit/domain/normalization/test_target_ion_channel_gating.py tests/unit/iuphar_target_class/test_ion_channel_gating.py tests/contract/test_ion_channel_gating.py
```
