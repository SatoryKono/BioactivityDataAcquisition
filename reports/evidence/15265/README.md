# #15265 — остаток AUD-015: 1694 ID шага 7 и доля моды

Физическая сверка исторической когорты шага 7 на закреплённых кандидатных
Delta-таблицах. Код каскада не менялся. Синтетика не использовалась.
`production_cutover=false`. Родитель #15230 остаётся OPEN. RF-117 — только
документированный BLOCKED по `RF117-LEGACY-GOLD-EXCEPTION-2026-12-23`, не PASS.

## Закреплённые таблицы

Каталог `data/campaigns/target-classification-15101/output` взят с
`cursor_back/15159-qualification-prep-b078` (`a4a6acb639`). Идентичность —
UUID, Delta version, SHA-256 активных Parquet и LF-хеш ключей `target_id`.

| Поверхность | UUID | version | rows | keys SHA-256 LF |
| --- | --- | --- | --- | --- |
| Target Silver | `df3a296a-1664-452f-9982-87b87b844a32` | 22 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Target Gold | `c78e694f-1733-454c-bfc4-70b5d50422b0` | 11 | 9142 | `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf` |
| Composite Silver | `377ffe59-f4dd-440e-b1de-b2e01414302e` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Composite Gold | `fb861691-38fc-4083-b2f9-8e4ddf25b62e` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |

Профиль: `769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716`.
Admission: `fe38e3e6e3d69d4f3d8596e19ca791170fe1a42defd609e48c945a1c81c97a9a`.
Каталог каскада: `e59c34801986cfad0a7fd7d09da7a23293e2a8deae5b55b63c55aec3b600aff9`.
Все пять `donors_sha256` из `admission-v1.json` совпали с пересчётом доноров.

Composite Gold не содержит входных колонок каскада. Инвариантность Composite
считалась по признакам Composite Silver; readback назначения — по ключу
`target_id` на Composite Gold. Классификационные поля Silver/Gold совпали
на всех 1694 ID.

## Когорта 1694

Реестр `reports/evidence/15155/step7-1694.csv`
(`e27f6db6fc0febc22c91780afa701a5356682f4d4a44e3ea4cb6f88742346bd1`) и
post-#15158 join
(`d733bcaadaa5a11421ab08f73152c22f9a28c05db4e9b8f753118c7f6e43e22f`).

Все 1694 ID присутствуют на четырёх таблицах. Пересечение с #15158: 97 ID,
95 `APPLY` / 2 `REJECT`. Ни один из 97 сейчас не остаётся на шаге 7.

По каждому ID в `per-id-1694.csv`: исходные parent/mode/step 7, итоговое
назначение, шаг, источник, evidence hash, раздельные флаги изменения метки
и шага, L1–L5 protein class на Composite Gold.

На Target Gold: filled 1569, null 125. Это измерение текущих таблиц.

## Доля шага 7 на одном знаменателе

Исторически шаг 7 = 1694 назначения.

Target Gold, знаменатель 9142:

- до: 1694 / 9142
- после, остаток когорты: 1090 / 9142
- после, все назначения шага 7: 1361 / 9142 (D2-B `step_7_fallback_count=1361`)

Доля моды на Gold снизилась. 271 текущих назначений шага 7 не входили в
исторические 1694; они перечислены отдельно и не подменяют сокращение
справочником доноров (`n` записей моды).

Composite Gold, знаменатель 10714: остаток когорты 1090, табличный шаг 7
= 1377 / 10714 (D2-B).

Раздельно по Target Gold / 1694:

- метка сохранена и шаг 7: 1083
- метка сохранена, шаг/источник изменён: 12
- метка изменена, шаг 7 сохранён: 7
- метка и шаг изменены: 592

## Остаток parent → subclass

На остатке шага 7 всех четырёх таблиц: 1090 `COMPATIBLE_PAIR`,
0 `PARENT_OR_UNADMITTED_LABEL_CONFLICT`.

## Batch / order invariance

Оставшиеся назначения шага 7 восстановлены в `unassigned` по
`prior_subclass_evidence` физической строки и заново спроецированы
`CandidateCascade` на том же `donors_sha256`. Replay совпал с физической
таблицей побитово. Batch 1 / 100 / 1000 / full и порядки sorted, reversed,
shuffle seed 15265, table order дали 0 расхождений.

## Файлы

- `per-id-1694.csv` — поимённый receipt
- `overlap-97.csv` — пересечение с #15158
- `new-step7-not-in-historical-1694-target-gold.csv` — новые шаги 7 вне когорты
- `qualification-receipt.json` — пины, метрики, инвариантность
- `SHA256SUMS` — хеши пакета
