Version: 1.0.0
Status: Accepted
Class: internal-published
Owner: BioETL Team
Related: ADR-065

# ADR-066 Enzyme working subclass for multiple EC classes

## Context

A single protein can catalyse reactions in different top-level Enzyme Commission
(EC) classes. Reporting all its EC classes as one enzyme class loses information.
Pooling annotations across proteins can produce the same apparent mixture.
The working subclass therefore depends on the identity and scope of the evidence.

[ADR-065](ADR-065-target-effective-subclass-projection.md) governs
`effective_subclasses` in candidate Target contracts standalone `4.0.0` and
Composite `2.0.0`. Its production cutover is pending. This decision governs the
separate scalar `target_working_subclass` and its pairing with `effective_class`.

## Decision

Publish `effective_class = Enzyme` and
`target_working_subclass = Multifunctional` for a clean mixture. Apply the
following precedence in both writers.

1. Evaluate the reviewed UMPS form first. A full match for `CHEMBL5216` keeps
   `same_protein_reviewed_form`, the hashed `form_review` evidence and the
   existing `local_rule` class source. For a multiple-group row on any other form of that target,
   leave the working subclass empty even when its EC groups are `[2, 4]`.
   This covers domain constructs, sequence mismatches and other UMPS forms
   that carry the same codes.
2. For another `SINGLE PROTEIN`, require a bound component and reconciled
   evidence scoped to that component. The subclass selector must report
   `multiple_groups` with at least two distinct recognised top-level EC
   categories in `1..7`. Set the working subclass to `Multifunctional` with
   reason `multiple_confirmed_ec_subclasses`. Omit `form_review` and
   `form_review_reason`. Category 7 counts in a mixture, including `{1, 7}`.
3. Keep the existing result for conflicting providers (`conflicting_sources`),
   a contradictory activity name (`conflicting_activity_name`), and pooled
   components (`insufficient_evidence`). A missing UMPS reaction leaving
   `single_group` with `[2]` cannot establish multifunctionality.

One valid EC class, including one accompanied by malformed input, keeps its
specific `Enzyme.<Label>`. Category 7 alone gives `Enzyme.Translocase`. The
invalid pair `2.-.1.-|8.4.-.-` supplies no class. The published class for a
qualifying mixture is the literal `Enzyme`. The policy introduces neither a
dotted multifunctional class nor a multitarget class.

Reconciliation continues to leave `selected` empty for `multiple_reported`.
On the joined path, use the reconciled groups at the effective-class fallback
after existing channel, axis-version and reviewed-enzyme decisions. Retain
the existing defaults for callers of the independent subclass projections.

## Consequences

The implementing change will seal the working-subclass rule as
`enzyme-ec-subclasses-1.2.0` and the projection as `2.2.0`. Use strategy B
to rebuild on a fresh storage root for existing `2.1.0` markers. This decision
does not authorise an in-place Silver rewrite or promise cross-version reads.
`EFFECTIVE_SUBCLASS_VERSION` stays at `1.1.0` and
`EFFECTIVE_SUBCLASS_V4_VERSION` stays at `1.2.0`.

The transporter policy, the local `policy.py` catalogue and the phase 1
`SKIP` gate retain their current scope. Implementation and the writer contract
tests follow in [#14199](https://github.com/SatoryKono/BioactivityDataAcquisition/issues/14199).
