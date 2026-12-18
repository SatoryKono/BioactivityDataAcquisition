# Versioned subclass approvals (RF-101)

Versioned registry for 979 owner-approved subclass decisions (RF-005c).

- **Source outside Git:** `rf005c-user-approved-979.csv` SHA-256 `9090ae652c0ee8950650998779eeff53917bcafa35f12f26b73318c44952b76f`
- **Local cross-check:** `reasons-979.csv` SHA-256 `93d1e9ea8d7470506fc4148a53b51b7a52a544d4d026cb8e1b63c374d64f561a`
- **Sorted target_id LF SHA-256:** `8fe3d0204b0f295fcd13435465ad58807658b8b0c1a55d0317bf303d066a801b`
- **Control run:** `verify-979-20261218T080723Z` on `1b5892a6` / `e5216daa`

Structure per version directory `v1`:

- `manifest.json` — raw-bytes SHA, sorted-keys SHA, canonical-registry SHA, package counts (594+42+343=979), L2C overlap (6)
- `BLOCKED.md` — reason when source absent

Import is deterministic: raw bytes checked before decode, sorted keys checked, canonical records hashed in stable order. Duplicate target_id, unknown parent, identity mismatch stops build. USER_APPROVED does not auto-admit.

If source CSV is absent, loader returns BLOCKED and does not synthesize rows.
