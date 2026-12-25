# #15264. Пакет доказательств и qualification receipt

Родитель: #15230. Ссылки: #15159, epic #15151, связано с #15277.
`qualification_status=BLOCKED`. `production_cutover=false`.
Исторический `reports/evidence/15101/passport.json` не копировался и не
переписывался (SHA-256 `3534d7150a9d2973d0641bf30109f40c8f090e44092dc24f5eb0679f37cc27ed`).
Production defaults остаются Target `3.7.0` / Composite `1.7.0`.
Код классификации не менялся. Синтетика не создавалась.
Закрывающий PR не открывался: обязательные пункты #15230 не приняты.

Локальные receipts `D:\github\BioactivityDataAcquisition-worktrees\15230-physical-qual-2984\reports\local\20261224-v40-qual-2984`
на этой VM отсутствуют. Пакет собран повторным физическим чтением
кандидатных Delta с `cursor_back/15159-qualification-prep-b078`
коммита `a4a6acb6391accdc3b8b0a8d5e7e6bd4ad3b0d1d` и tooling
`origin/main` `610bd38fdbdfaad26616c744f0400fd925e35b8e`.

## Кандидатные таблицы

| Поверхность | Delta ID | Version | Строк | Key SHA-256 LF |
| --- | --- | ---: | ---: | --- |
| Target Silver | `df3a296a-1664-452f-9982-87b87b844a32` | 22 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Target Gold | `c78e694f-1733-454c-bfc4-70b5d50422b0` | 11 | 9142 | `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf` |
| Composite Silver | `377ffe59-f4dd-440e-b1de-b2e01414302e` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |
| Composite Gold | `fb861691-38fc-4083-b2f9-8e4ddf25b62e` | 0 | 10714 | `900e41134c3a0ffc8e471b188d55923ee4d92790a2c1deea19ef61e46b48a6b4` |

Профиль всех четырёх: `769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716`.
Полный receipt: `qualification-receipt.json`.

## Измерено, не принято

- Standalone ≥85/103: native control Silver 1000 отсутствует. На полном
  Target Silver RECONSTRUCTED_103 qualifying без step 7/8 = **56/103**.
- Composite Gold ∩ 9142 qualifying до шага 8 = **6457/9142** < 9121.
  Даже заполненный working после всех шагов = 8302/9142 < 9121.
- 71 overlap: 71/71 NULL / `requires_review` / `unassigned`, APPLY нет.
- D3-A 193×4=772: `false_admits=0`, `original_invalid=118`, `passed=false`.
- Control 1000/922 и четыре native rollback-таблицы отсутствуют.
- RF-117 только документированный BLOCKED, не PASS.

Фиктивный PASS запрещён. #15230, #15159 и #15151 остаются OPEN.
