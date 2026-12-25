# #15258. Закрепление аутентифицированных физических входов Delta

Родитель: #15230. Epic: #15151. `qualification_status=BLOCKED`.
`production_cutover=false`. Исторический паспорт
`reports/evidence/15101/passport.json` не переписывался
(SHA-256 `3534d7150a9d2973d0641bf30109f40c8f090e44092dc24f5eb0679f37cc27ed`).
Production defaults остаются Target `3.7.0` / Composite `1.7.0`.
Код классификации не менялся. Синтетика не создавалась.

Идентичность входа проверяется по receipt: UUID, Delta version,
SHA-256 активных Parquet и профили. Совпадение числа строк само по себе
идентичность не подтверждает.

## Что прочитано физически

Четыре кандидатные таблицы взяты с
`cursor_back/15159-qualification-prep-b078` коммита
`a4a6acb6391accdc3b8b0a8d5e7e6bd4ad3b0d1d` и прочитаны
`scripts.ops.target_qualification_tooling.load_table_rows`.

| Поверхность | Delta ID | Version | Строк | Key SHA-256 LF |
| --- | --- | --- | ---: | --- |
| Target Silver | `df3a296a-1664-452f-9982-87b87b844a32` | 22 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Target Gold | `c78e694f-1733-454c-bfc4-70b5d50422b0` | 11 | 9142 | `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf` |
| Composite Silver | `377ffe59-f4dd-440e-b1de-b2e01414302e` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Composite Gold | `fb861691-38fc-4083-b2f9-8e4ddf25b62e` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |

Профиль всех четырёх таблиц: `target_class_profile_sha256`
`769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716`.
Полный receipt: `reports/evidence/15258/input-pin-receipt.json`.

Профиль кандидата RF-007 закреплён файлами:

- `configs/reference/iuphar/2026.3.1/profile-gold-family-v3.1.json`
  SHA-256 `769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716`
- `configs/reference/iuphar/candidate-v4/admission-v1.json`
  SHA-256 `fe38e3e6e3d69d4f3d8596e19ca791170fe1a42defd609e48c945a1c81c97a9a`

Исторический профиль #15101 Gold v0 `v37-offline-005`:
`configs/reference/iuphar/v37-offline-005/profile-offline.template.json`
SHA-256 `4357fa9313cfe8cf43496d1f07babb53e8fe43021404833cd6ef58e46ecfb477`.

Проекции `silver/composite/target_classification` и
`gold/composite/target_classification` как полный Composite не использовались.

На tip той же ветки (`bf94a789`) Composite UUID другие:
Silver `0d2303fa-3a84-4c1f-aaac-9c36b371bd79`,
Gold `2252ee8f-7b9c-4720-a832-dffe0277630b`. Этот receipt закрепляет
только коммит `a4a6acb639`.

## Сверка с паспортом #15101 и AUD-017

На путях кампании лежат кандидатные UUID, не исторические пины паспорта
`459c236d-0274-4fc3-9287-a092625ae9be` / `c7398de6-1602-4a86-a1df-894efa019ce7`.
Ключи Silver/Gold совпали с AUD-017 (`900e4113…` / `e0155f93…`), UUID,
version и SHA-256 активных Parquet — нет. Манифест
`reports/evidence/15153/control-criterion-v1/manifest.json` SHA-256
`b954f65185b424f5bfb6939a10a2f39cf5a2439e2ec9121e675b3dc7dc0a6038`.
Утверждённый proposal SHA-256
`d3b680a1eadc35d10de33f0ee0492ddfe51dd3082b7e6fb521c4a275af8f9c54`.

## BLOCKED: точный перечень отсутствующих входов

- Исторические #15101 Target Silver/Gold v0 и проекции классификации
- Source Silver v24 `74b18345-f598-419c-8141-e64b8d434076` и Gold v13
  `1ae0e175-045e-418f-b537-e6623be4aabb`
- Native control Target Silver `eff1f50c-8415-4e63-a44a-13f23697d590` / 1000
- Native control Target Gold `1dac40ee-3f58-4740-a277-9fc34bfd13a4` / 922
- Native control Composite Silver `d60d201f-e0b2-4cb4-a908-d78d3cf5b950` / 1000
- Native control Composite Gold `a84b6876-0a3d-4a11-9026-8cf602abdbb1` / 1000
- Composite-5 UUID `7a804827-…` / `3ca40178-…` / `5cd3ae84-…` / `0c2b45bc-…`
- `bronze/iuphar`: NOT FOUND
- Bronze `chembl/target/2026-12-21`: 197/197 пакетов из
  `reports/evidence/14807/batches.csv` отсутствуют

RF-117 остаётся документированным `BLOCKED` по
`RF117-LEGACY-GOLD-EXCEPTION-2026-12-23`, не PASS.
#15230 остаётся OPEN. Закрывающий PR не открывается, пока native control,
исторические пины и Bronze не закреплены receipt.
