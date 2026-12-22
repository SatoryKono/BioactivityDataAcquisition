# RF-005 terminal accounting under ADR-068

The preliminary audit reads the four-table passport #15101 and the actual Target
Silver/Gold tables version 0. The Gold residual matches all 21 passport IDs,
including CHEMBL6067278. One of the 21 has a directly bound ChEMBL37 candidate
classification (CHEMBL2669, `Enzyme / Regulatory enzyme subunit`). The other 20
lack a confirmed parent from the admitted mapping and stay unknown in this audit.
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

The terminal V40 branch preserves nullable values and records structured reason
and `preserve_nullable` disposition in the candidate evidence. No uncharacterized
placeholder is counted as a scientific subclass. These baseline results precede
the full candidate replay, qualification and independent disposition of held rows.
