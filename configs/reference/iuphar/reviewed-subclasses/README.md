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
