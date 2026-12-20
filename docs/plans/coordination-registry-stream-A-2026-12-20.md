# Координационный реестр потока A — 2026-12-20

**STREAM A, BASE_BRANCH main `f130b590ffd`, PIPELINES chembl_target/composite_target, BASELINE Gold Delta v13, 9142/10714, TARGET_FIELD effective_subclasses**

| Issue | Этап | Приоритет | PR | HEAD SHA | статус Issue | локально | CI на head | научная | квалификация | регрессии | GO/NO-GO |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 14626 [L2 RF-111] | A1+A6 | P0 | [#14748](https://github.com/SatoryKono/BioactivityDataAcquisition/pull/14748) `codex/14626-plan` | `bb0a8fd81c5` | OPEN план готов, итог открыт | `docs/plans/14626-RF111-independent-review-plan.md` | pending | BLOCKED — ждёт эталона | BLOCKED | — | NO-GO |
| 14634 [L2 RF-115] | A2 | P0 | [#14750](https://github.com/SatoryKono/BioactivityDataAcquisition/pull/14750) `codex/14634-protocol-check` | `—` | OPEN BLOCKED | `docs/plans/14634-protocol-A-verification-BLOCKED.md` | pending | BLOCKED — нет протокола A 254 ID, 39/16 | — | — | NO-GO |
| 14657 [L3A TC-RF-210] | A3 | P0 | [#14750](https://github.com/SatoryKono/BioactivityDataAcquisition/pull/14750) `codex/14634-protocol-check` | — | OPEN BLOCKED | `docs/plans/14657-L3A-fixation-BLOCKED.md` | pending | BLOCKED | BLOCKED — ждёт #14649-14656 | 10 714/9 142 не сверены | NO-GO |
| 14679 | A4 | P1 | [#14749](https://github.com/SatoryKono/BioactivityDataAcquisition/pull/14749) `codex/14679-pipeline-control2` | `72253e8b584` | OPEN автономно готово | `test_pipeline_controls_14679.py` 5/5 PASS | pending | — | BLOCKED — Delta-readback после #14627 | синтетика PASS | NO-GO (наблюдение) |
| 14625 [L2 RF-110] | A5 | P0 | — | — | OPEN BLOCKED | — | — | — | BLOCKED — ждёт #14624 | 9142 vs operational/Gold v13/L2C/кандидат, 193=90+103 pending | NO-GO |
| 14627 [L2 RF-112] | A7 | P0 | — | — | OPEN BLOCKED | — | — | — | BLOCKED — нет 2×2 прогонов | composite cache 10714 pending | NO-GO |
| 14629 [L2 RF-114] | A8 | P0 | — | — | OPEN BLOCKED | реестр здесь | — | — | BLOCKED | RF-100–117 не сведены | NO-GO |

**Передачи:** в `#14634` → `#14617` только `подтверждение заморозки`/`SHA-256`/`схема`/`слепые входы`/`версия протокола`; закрытые ответы — только `#14626` с журналом. В `#14629` — реестр выше.

**Окружение:** `GH CLI`/`python`/`worktree` блокеры устранены обходом (`GH_CONFIG_DIR` sandbox, `myvenv` `3.13.18`, `--env-example-approved`, `BIOETL_PYTEST_TEMP_ROOT`/`cache_dir`); `worktree` изоляция для `14626` нарушена (in-place), зафиксировано. `ALLOW_TECH_DEBT_INCREASE=false`, `ALLOW_PRODUCTION_ACTIVATION=false`.

**Итог программы:** вся серия `NO-GO` до человеческих утверждений и сборки L2D, 4 прогонов `#14627` и регрессий `#14625`.
