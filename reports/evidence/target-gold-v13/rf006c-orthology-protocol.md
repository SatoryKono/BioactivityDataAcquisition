# Протокол RF-003b: пригодность доноров (#14684)

Status: BLOCKED
Issue: #14684
Base: `0af9b567c5774729de2da4b61a4691e328c2093b`
Version: `rf006c-orthology-1`
Profile and Gold tables: unchanged
Transfer: 0
New concrete subclass recipients: 0

## Inputs

UniProtKB release recorded by `rf003b-review.json`: `2026_04`, as of `2026-12-17`.
IUPHAR family and targets: `configs/reference/iuphar/2026.3.1/`.
EC row: `configs/reference/iuphar/v37-subclasses-offline/enzymes.csv`.

| File | SHA-256 |
| --- | --- |
| `rf003b-pairs.csv` | `8a3c32fd7afef286ef15835e3afb59308c2b684c797553602ff9d49af53453d0` |
| `rf003b-review.csv` | `bdc1a05d03348fccc59b9f27040893c369e9c8aba42b34c20f3763a8ea55a768` |
| `rf003b-review.json` | `71428088f9ba9de0def70fce879c47cad5bbf0d1e256f5e78b69be8a1707397a` |
| `rf005c-remaining.csv` | `b3501210932cb87052b4f086ad3fe5c49e17f4bf86584382c6b0011baf6e9521` |
| `rf005a-operational.csv` | `dbb9e1ea644ff794389e9e345a4d6532edab2aae59416c3d98da6afc4f062ac0` |
| `_IUPHAR_family.csv` | `3d56abada7f06068af153eca88e3b0d9fc04755ba319fd2d9acc00033875ecc3` |
| `targets.json` | `7ae2abf8b7f5fc1047512c112076d08bd3c9c10e94b8e058ba8573e925c0fcb2` |
| `enzymes.csv` | `76c1d3360387a39ab3fbe80fafe0d4593fba38b258a1b5a7c894b03568326753` |

## Command

```bash
PYTHONPATH=src python -m iuphar_target_class.orthology_donor_audit
```

## Balances

- 380 unique `(target_id, matched_id)` pairs, 251 donors, 150 recipients.
- Donors: 241 official + 9 local + 1 `ec_rule`.
- Recipient outcomes: 133 HOLD, 15 PROPOSAL_PENDING, 2 HYPOTHESIS_REJECTED.
- Frozen `transfer=NO` is kept on every pair and recipient.
- 12 HOLD recipients with `class_delta=RF006_CHANGE` wait for #14681.
- Nine local-subclass pairs cover five recipients.
- Three recipients have disagreeing candidate classes and need arbitration:
  CHEMBL3988612, CHEMBL5303550, CHEMBL5647.
- Evaluation split is by related recipient groups: 59 development, 91 verification.
  Accuracy is `NOT_VERIFIABLE` because independent labels are absent.
- Coverage delta is 0. Family or role evidence alone does not add coverage.

## Local subclass

CHEMBL1615382 keeps the official parent `Enzyme`. The ledger subclass is local
`Transferase`. The family row for IUPHAR 2695 is `Enzyme.Transferase`.
Withdrawing the local label leaves transfer forbidden. The parent label does
not authorize `Transferase`.

The other eight donors keep parent `Transporter` and local subclass `SLC`.
Four of them (IUPHAR 935 and 882) have official type
`Transporter.ATP-binding cassette transporter`. That family disagreement blocks
an SLC transfer. The other four official types agree with SLC after vocabulary
normalization, and transfer remains forbidden.

No addressable local rule id, version, taxon scope, or form scope was found in
the repository. Rule provenance is `LOCAL_RULE_PROVENANCE_BLOCKED`.

## CHEMBL5303564

Component 20475, taxon 9823, accession A0A287BRW8, entry version 47.
`enzymes.csv` records EC 6.2.1.45 and `identity_or_record_hold`.
Pinned UniProt observation on 2026-12-20: gene UBA6, protein
Ubiquitin-like modifier-activating enzyme 6, length 1396.
ChEMBL target name is Gonadotropin-releasing hormone receptor; the component
description is UBA6. ChEMBL and UniProt sequences match
(`7521c5605e84e7992167c026ca8e455f9ead4d133d9a1c71c556c331cd7cf308`).
The experimental construct is absent from the repository: BLOCKED.
Transfer to CHEMBL3988612, CHEMBL5303550 and CHEMBL5647 stays NO.

## Source re-read 2026-12-20

Pinned snapshot files named by `rf003b-review.json` are still absent (472).
Live responses do not recover those bytes: NCBI hash matches 0/369, Ensembl
hash matches 1/103. The current re-read is recorded in
`rf006c-source-reread.json`.

- Frozen `ncbi_match=True` confirmed on 284 pairs. 53 pairs frozen as False
  now return the recipient gene id. Frozen fields are not rewritten.
- All 67 nonempty frozen `compara` values match the current Ensembl homology
  type on the frozen recipient gene. All 18 frozen protein links hit the
  current homology protein and are `ortholog_one2one`.
- Donor UniProt taxon and entry version match the frozen ledger for 251/251.
- 140 active recipients keep the frozen entry and sequence version. Ten
  recipient accessions are deleted in current UniProtKB. CHEMBL2304408 is
  taxon 9593 in the pair row and 9595 in current UniProtKB.
- Recipient FUNCTION comments are not transfer confirmation. Experimental
  evidence codes, similarity codes, text, and absence are separated in the
  re-read file. Transfer confirmation remains `NOT_ESTABLISHED`.
- CHEMBL5303564: UniSave v1 is 1258 aa named GnRH receptor with gene UBA6;
  current entry is 1396 aa, gene UBA6, EC 6.2.1.45, and the FUNCTION comment
  is still the GnRH receptor text. ChEMBL component sequence matches the
  current UniProt sequence. ChEMBL activity count is 0. Experimental
  construct: NOT_FOUND.
- The 12 shared recipients are operational Receptor and Gold v13 Ion Channel.
  #14681 has not returned a parent verdict.

## Limits

- Function conservation at the recipient is not established for transfer.
- #14681 and #14661 are open. Independent arbitration and accuracy labels
  are absent.
- Local rule id, version, and form/taxon scope for the nine local subclasses
  were not found.
- #14617 receives no approved transfer decision.
- #14669 may read the three ledgers. Coverage credit remains 0 until an
  accepted concrete subclass exists for a unique recipient.

## Ledgers

- `rf006c-donor-ledger.csv` `278833dab913fff278f8085cf03f082b7724877e4ea4e10ed9d384e6f17502a6`
- `rf006c-pair-ledger.csv` `9f129d5663a5453216e8048a2b13aefc86d124acf4df43f6300a3724bc165a1b`
- `rf006c-recipient-ledger.csv` `4f35ccfe69a8c9db8621913a4cdbf70c9b91831674bf3094b10869c38e2f7510`
- `rf006c-source-reread.json` `fd73a11cc4f0723494cb4779a159d20c03d984e4909f4790334aa6e817cd215f`
