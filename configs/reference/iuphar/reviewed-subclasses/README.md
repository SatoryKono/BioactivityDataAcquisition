# RF-101 owner registry v1

Keep the original owner CSV outside Git. Pass its path explicitly to
`load_reviewed_subclass_registry(Path("configs/reference/iuphar/reviewed-subclasses/v1"), source=owner_path)`.
A missing file blocks the import. The importer checks the exact byte digest
before parsing, checks key and canonical digests, and preserves all six L2C keys.
The GPCR alias is normalized only in GPCR_42. EC_343 uses ec_class for the
label and preserves ec_candidate separately. A previous owner label is history.

The canonical digest covers the imported events before binding. Use
`bind_gold(decision, current_gold_v13_row)` to check identity and capture form
and prior state separately. Imported decisions remain pending scientific
review. Neither import nor binding admits a production profile.

## RF-105 GPCR inventory (#14620)

`verify_rf105_inventory` rebuilds the 44 research Receptor IDs from
`reports/evidence/target-gold-v13/rf005c-remaining.csv` and the rf001a/rf003b
ledgers. The 42 `GPCR` abbreviations load only from the owner CSV above.
A missing owner file keeps the inventory `BLOCKED` and does not reconstruct
those 42 IDs from aggregates. `CHEMBL4892` stays `REVIEW_DISAGREEMENT`.
New assignments remain 0. The current ordinary and Composite readers still
accept an unproven GPCR label on an unassigned Receptor; the independent
`accepted` path rejects that substitution. The five-parent route in #14635
must land before this set is loaded.
