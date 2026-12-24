# RF-005 terminal accounting under ADR-068 1.3.0 Variant B

The preliminary audit reads the four-table passport #15101 and the actual Target
Silver/Gold tables version 0. The Gold residual matches all 21 passport IDs,
including CHEMBL6067278. One of the 21 has a directly bound ChEMBL37 candidate
classification (CHEMBL2669, `Enzyme / Regulatory enzyme subunit`) on Composite.
The other 20 lack a confirmed parent from the admitted mapping. After ADR-068
1.3.0 Variant B they receive the accounting fallback
`Other Protein Target` / `Uncharacterized proteins` / `fallback`.
`gold-remaining-21.csv` SHA-256
`2fa568a4bd4cbda878ce9844e97fd52b6520e16bf3db6209f0412fdea3cac0bc`.

The full Silver-only set contains 1,572 IDs with 431 missing working subclasses,
401 missing both working subclass and parent and 1,141 filled working subclasses.
The baseline audit routes 148 to a mapped candidate, 269 to unknown parent,
11 to no admitted subclass evidence and 3 to incomplete identity. Two of the
three are exactly the `NO_COMPONENT` controls CHEMBL5500294 and CHEMBL5500295.
The additional CHEMBL3390824 has component 9735 but three accessions, so the
single-component scope fails closed.
`silver-only-1572.csv` SHA-256
`b6ab27956da2f670e299e63124c17ac4c4e7f835aff1c7526e926404f30b5a12`.

`Uncharacterized proteins` is never counted as a scientific or specific subclass.

## Named review on the current candidate branch

`rf005-gold-43-disposition.csv` records all 43 Gold IDs: 22 historical
#15101 assignments are retained with UniProt-bound notes, CHEMBL2669 stays a
Composite mapped candidate, and the other 20 residual IDs receive ADR-068
Variant B. `rf005-silver-1572-disposition.csv` records all 1,572
Silver-only IDs, including the 431 scalar gaps, 401 both-null rows and the
three `INCOMPLETE_IDENTITY_KEY` controls CHEMBL5500294, CHEMBL5500295 and
CHEMBL3390824.

Admitted step 1/3/4/6 overlays prefer ABC and F-type ATPases over frozen
Transporter mode SLC when the name, GO, family or Pfam evidence is present
and the parent is already Transporter. Step 8 remains the accounting
terminal after ChEMBL `protein_class` (#15155) and step 7. A missing parent
with a complete identity becomes Variant B. A known parent without an
admitted subclass stays with that parent and a NULL working subclass.
HOLD/REJECT, incomplete identity and out-of-scope rows keep a named skip.

#15155 is on `main` at `09961517`. Composite order is steps 1–2, then
ChEMBL protein_class, then steps 3–7, then step 8. The four denominator
metrics 1 000 / 922 / 10 714 / 9 142 still require the final physical
tables. Those tables are absent from this checkout. The earlier standalone
diagnostic below is comparison evidence only. Historical Composite Gold 1.7
remains BLOCKED under RF117-LEGACY-GOLD-EXCEPTION-2026-12-23, not PASS.

## Earlier full standalone diagnostic (59a84000583a)

The isolated Target V4.0 workflow on source commit
`59a84000583a7f2e71f8200832838698bafa392c` exited 0. The readback
manifest `rf005-physical-cohort-summary.json` binds its two physical
Delta identities to the exact historical passport and baseline ledgers.
Each named ID is recorded in `rf005-physical-gold-21.csv` or
`rf005-physical-silver-1572.csv`. That diagnostic predates Variant B and
records the earlier nullable terminal. It is not a final-SHA readback.

Silver-only is the exact difference of the 10,714 Silver and 9,142 Gold
key sets. Of the 1,572 rows, 1,166 have both fields (specific tier);
406 remain NULL in both fields, with 403 `UNKNOWN_PARENT` and three
`INCOMPLETE_IDENTITY_KEY`. Those three include CHEMBL5500294 and
CHEMBL5500295 (both component and accession absent) and CHEMBL3390824
(non-unique accession set). Compared with #15101, 30 missing scalar labels
are filled and five previously filled scalar labels are now NULL.
`rf005-silver-only-losses-same-input-v37.json` proves that all five
are also NULL in the V37 replay on identical cached inputs, each with
`iuphar_match_status=source_unavailable`. Their historical source
discrepancy remains visible.

The four separate denominator metrics (1000 control Silver, 922 control
Gold, 10,714 full Silver, 9,142 full Gold) from that earlier diagnostic
are in the summary, including specific, generic, unresolved and empty
tiers. They are not the final-SHA physical metrics. The original RF-005
505-ID cohort is only reported in the historical issue as 484 class
fills, three paired fills and 21 residuals. #15101 passport publishes the
exact 21 remaining IDs but does not publish all 505 IDs. Earlier RF-005a
685/723 and RF-005c 3,617 populations are distinct. Full 505-ID accounting
remains unverified. Final-source physical readback, joined Composite
readback and independent scientific qualification stay BLOCKED while
`data/campaigns/target-classification-15101/output` is absent.
