# Финальный подсчёт и регрессия для #14901

Проход от 21 декабря 2026 года на базе `4990be950332adbdedaeb5d655e3b07c6271fd4d`.
Когорта регрессии — 83 ID объединения методов #14899 после чтения #14900.
Принятых новых назначений нет. Порог 8 228 из 9 142 не достигнут.
Родитель #14790 этим результатом не закрывается.

## Входы

- Gold v13 `1ae0e175-045e-418f-b537-e6623be4aabb`, знаменатель 9 142.
- Silver v24 `74b18345-f598-419c-8141-e64b8d434076`.
- Ключи Gold восстановлены из `reports/evidence/14801/targets.csv` (`gold=True`).
- Остаток RF-005c: `reports/evidence/target-gold-v13/rf005c-remaining.csv`.
- Объединение #14899 и чтение #14900.

Хеши входов и выходов записаны в `count.json`.

## Результат

| Величина | Значение |
| --- | ---: |
| Знаменатель Gold v13 | 9142 |
| Уникальные ID с конкретным подклассом | 5525 |
| Остаток без конкретной метки | 3617 |
| Порог 90% | 8228 |
| Дефицит до порога | 2703 |
| Принято в этом проходе | 0 |
| Отказано в когорте регрессии | 83 |
| Потеряно конкретных назначений | 0 |

Целочисленная граница: `10 × 5525 = 55250 < 9 × 9142 = 82278`.
Статус родительской цели #14669/#14790: порог не выполнен.

Хеш множества 5 525 конкретных ID: `ed30a254210516fe965ef4793c5e56dcaca13c912bb89f30d08b776dc42d2487`.
Хеш ключей Gold: `e0155f9395124438adad81088f32a89da334aa7eabef09b9ebe81e6100b252bf`.

## Контроль ролевых меток

По provenance V37 у девяти ID конкретная метка ролевая. Все девять входят в 5 525 и отсутствуют в остатке.
Исключение только этих ID даёт 5 516. До 8 228 тогда недостаёт 2 712.

- `CHEMBL1950`: Enzyme inhibitor.
- `CHEMBL2117`: Regulatory enzyme subunit.
- `CHEMBL2393`: Regulatory enzyme subunit.
- `CHEMBL2453`: Regulatory enzyme subunit.
- `CHEMBL2506`: Regulatory enzyme subunit.
- `CHEMBL3143`: Enzyme cofactor.
- `CHEMBL3847`: Regulatory enzyme subunit.
- `CHEMBL3860`: Enzyme-associated protein.
- `CHEMBL4928`: Regulatory enzyme subunit.

Шесть L2C остаются в остатке и в 5 525 не входят: `CHEMBL1250349`, `CHEMBL2311237`, `CHEMBL4105913`, `CHEMBL4630804`, `CHEMBL4680035`, `CHEMBL5045`.

## Отказано поименно

- `CHEMBL1075029`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075058`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075061`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075071`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075094`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic leucine zipper domain TFs; HOLD_NO_ADMISSION;MEMBERSHIP_ONLY;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075104`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Transferase; Hydrolase); HOLD_NO_ADMISSION;CASE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075125`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075132`: Other Protein Target, generic, ["Other protein targets"]; предложения Heat shock proteins; HOLD_NO_ADMISSION;PROPOSE_NODE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075139`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD_CASE;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075141`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic leucine zipper domain TFs; HOLD_NO_ADMISSION;MEMBERSHIP_ONLY;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075142`: Other Protein Target, empty, []; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075148`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic leucine zipper domain TFs; HOLD_NO_ADMISSION;MEMBERSHIP_ONLY;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075150`: Receptor, empty, []; предложения Nuclear receptor; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075183`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075186`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075194`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075198`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075199`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Oxidoreductase; Transferase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075219`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Oxidoreductase; Lyase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075234`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Transferase; Lyase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075236`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075237`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Hydrolase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075262`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075263`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075292`: Other Protein Target, empty, []; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF102_PARENT_HOLD;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075301`: Other Protein Target, empty, []; предложения Ribosomal proteins; HOLD_NO_ADMISSION;AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075306`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Lyase; Isomerase); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1075316`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;SUPPORTED;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075317`: Other Protein Target, generic, ["Other protein targets"]; предложения Methyllysine reader proteins; HOLD_NO_ADMISSION;HOLD_BROAD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1075323`: Other Protein Target, generic, ["Other protein targets"]; предложения Heat shock proteins; HOLD_NO_ADMISSION;CONFLICTING_EVIDENCE;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1163101`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1163111`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1163119`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD_AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1163122`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1163125`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1169600`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1229013`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD_CASE;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1250348`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;HOLD_CATALOG;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1250363`: Other Protein Target, empty, []; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1250366`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1250378`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1250379`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1250405`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1255129`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1255132`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;HOLD_AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1255137`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;NO_VALIDATED_MAPPING;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1255148`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;HOLD_EVIDENCE;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1255160`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1275217`: Other Protein Target, empty, []; предложения Chemokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1275219`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Transferase; Hydrolase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1275223`: Other Protein Target, generic, ["Other protein targets"]; предложения Heat shock proteins; HOLD_NO_ADMISSION;CONFLICTING_EVIDENCE;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1287622`: Other Protein Target, empty, []; предложения Methyllysine reader proteins; HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1287625`: Other Protein Target, empty, []; предложения Methyllysine reader proteins; HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1287626`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293205`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293206`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293230`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293256`: Other Protein Target, empty, []; предложения Cytokines | Growth factors; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293286`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293289`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293302`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293304`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293317`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293319`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF102_PARENT_HOLD;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1293321`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1641353`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1641359`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1649052`: Other Protein Target, empty, []; предложения Chemokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1649058`: Other Protein Target, empty, []; предложения Growth factors; HOLD_NO_ADMISSION;HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1649060`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;NAME_EXCLUDED;NAME_EXCLUDED;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL1667666`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Hydrolase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL1671611`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL2111`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Translocase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_PARENT_HOLD;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL2169735`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL3039`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Translocase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_PARENT_HOLD;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL3225`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL3522`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL3600279`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL3687`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED; регрессия UNCHANGED.
- `CHEMBL3817718`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;CASE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL4745`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL5132`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;CASE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ; регрессия UNCHANGED.
- `CHEMBL5291533`: Transporter, unresolved, ["Unresolved transporter subclass"]; предложения SLC; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;SUBCLASS_DRIFT;REPLAY_SLC_NOT_ADMITTED; регрессия UNCHANGED.

Принято: нет.

## Остаток

- Все 3 617 ID RF-005c: `0472f10c7a59e823ec20d7c2c93a5f80d760024c1742893237d9498d022fe7b8`.
- 3 534 ID вне когорты регрессии: `9fdfdd061545af6a9e657fbc5236536d2c81b0cf195bd0c71c975c3ceb32e81d`.
- Поименный список остатка: `reports/evidence/target-gold-v13/rf005c-remaining.csv`.
- Поименный список 9 142 ключей Gold восстанавливается из `reports/evidence/14801/targets.csv`.

## Ограничения

- Живые таблицы Gold v13 и Silver v24 в этой среде отсутствуют; parquet по UUID из #14830 заново не читался.
- Подсчёт выполнен по закреплённым артефактам: ключи Gold из #14801, остаток RF-005c, отказ #14900.
- Независимая проверка живого Delta не фабриковалась.
- Квалификационные прогоны #14627 остаются вне объёма этой подзадачи.
- Производственных записей нет.
