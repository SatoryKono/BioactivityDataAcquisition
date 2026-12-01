# EX-013 raw-source label candidates — incremental draft

This is not the owner-approved seed, a reviewed corpus, a qualification, or
authorization to run acceptance. It has no reviewer reference because no
reviewer has approved these additional candidates. The owner decision in issue
#13526 comment 5 (p.279) approves only the earlier three-case seed and a
negative control. This incremental extraction does not reproduce that seed or
claim to extend its approval.

The build script pins raw GtoPdb release 2026.3.1 at origin/main commit
`5369041d0fbff8e29e68e5f9d7f98ccfcd70a205`, SHA-256
`9e91ae4eed1e147f0c5b01dd2e0645c2d57edb39442114d3128c70232b0d39fb`.
Run `python tests/integration/iuphar_ex013_labels_builder.py` from this checkout
to reproduce the JSON. Record ordinal counts
data records after the version and header; line numbers are inclusive physical
lines and record hashes include original terminators. Input values come only
from the named species-specific raw column; target, raw type and family come
from the same raw record. Raw family IDs are not zero-padded or joined to
reviewed tables. Candidate methods are source-column categories, not a claim
that any classifier method has this exact contract.

The draft also includes gene symbols directly from the species-specific HGNC,
RGD and MGI symbol columns. The same ambiguity and subunit filters apply to
these values. Exact raw symbol associations are not adjudicated classifier
outcomes; case normalization and synonym handling are not assessed here.

For each species and method, take all distinct identifier
values in raw order, excluding blank and pipe-separated identifiers, rows
with subunit fields, and identifiers associated with more than one target in
the full source. This deterministic extraction is not a random or representative
sample. The same identifier may
appear in duplicate source records; the first eligible record is selected.
Missing subunit values do not establish whole-protein or complex status.
Same-target aliases, species and methods are correlated; no independent
support count is claimed. A raw source association is not independent
adjudication and may contain source errors. No negative labels are asserted:
absence from this selective corpus is not a no-hit oracle. Cross-species
field and modified-byte rejection checks are engineering negative controls,
not biological controls.

EX-005 admission policy at the pinned commit has SHA-256
`fbc145cd31b45918b9740646f8eeae99f24d0f9fd3aace5fd1438bef363cb136`,
`status=DRAFT`, null reviewer, placeholder scope, proposed min_support 300,
max_error 0.01, and one-sided 95% Clopper–Pearson upper bound. Those draft
values do not establish approved strata or qualify this sample. Before any
qualification, independently adjudicate labels and biological negative
controls, define actual method/scope contracts, sampling and independence,
approval, coverage, denominators, multiplicity and sufficient support.
No T01–T80, final profile, or acceptance was run as part of this artifact.
