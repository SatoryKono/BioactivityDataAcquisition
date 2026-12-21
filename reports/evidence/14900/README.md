# Полная классификация и чтение Target/Composite для #14900

Проход от 21 декабря 2026 года на базе `021a735017302a5c82aeb97a220dbec84410c0cd`.
Когорта — 83 ID объединения методов #14899. Принятых назначений нет.
Остаток RF-005c остаётся 3 617 ID.

## Входы

- Gold v13 `1ae0e175-045e-418f-b537-e6623be4aabb`, знаменатель 9 142.
- Silver v24 `74b18345-f598-419c-8141-e64b8d434076`.
- ChEMBL 37, первичные записи 83 мишеней.
- Ведомости #14899, RF-005c, #14814, #14813, #14801, #14816, #14818 и пакеты #14830.

Хеши входов и выходов записаны в `classification.json`.

## Результат

| Решение | ID |
| --- | ---: |
| Принято | 0 |
| Отказано | 83 |
| Остаток RF-005c | 3617 |

По каждому ID отказ: предложение объединения не получило допуска,
текущий Gold-подкласс остаётся пустым, общим или неразрешённым.
Историческое чтение Composite: 82 `GOLD_READ`, `CHEMBL5291533` — `SUBCLASS_DRIFT`.

## Отказано поименно

- `CHEMBL1075029`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075058`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075061`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075071`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075094`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic leucine zipper domain TFs; HOLD_NO_ADMISSION;MEMBERSHIP_ONLY;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075104`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Transferase; Hydrolase); HOLD_NO_ADMISSION;CASE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075125`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075132`: Other Protein Target, generic, ["Other protein targets"]; предложения Heat shock proteins; HOLD_NO_ADMISSION;PROPOSE_NODE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1075139`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD_CASE;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075141`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic leucine zipper domain TFs; HOLD_NO_ADMISSION;MEMBERSHIP_ONLY;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075142`: Other Protein Target, empty, []; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1075148`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic leucine zipper domain TFs; HOLD_NO_ADMISSION;MEMBERSHIP_ONLY;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075150`: Receptor, empty, []; предложения Nuclear receptor; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075183`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075186`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075194`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1075198`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1075199`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Oxidoreductase; Transferase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075219`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Oxidoreductase; Lyase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075234`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Transferase; Lyase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075236`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075237`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Hydrolase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075262`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1075263`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1075292`: Other Protein Target, empty, []; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF102_PARENT_HOLD;GOLD_READ.
- `CHEMBL1075301`: Other Protein Target, empty, []; предложения Ribosomal proteins; HOLD_NO_ADMISSION;AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075306`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Lyase; Isomerase); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1075316`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;SUPPORTED;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1075317`: Other Protein Target, generic, ["Other protein targets"]; предложения Methyllysine reader proteins; HOLD_NO_ADMISSION;HOLD_BROAD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1075323`: Other Protein Target, generic, ["Other protein targets"]; предложения Heat shock proteins; HOLD_NO_ADMISSION;CONFLICTING_EVIDENCE;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1163101`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1163111`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1163119`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD_AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1163122`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1163125`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1169600`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1229013`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD_CASE;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1250348`: Other Protein Target, generic, ["Other protein targets"]; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;HOLD_CATALOG;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1250363`: Other Protein Target, empty, []; предложения Basic helix-loop-helix (BHLH) TFs; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1250366`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1250378`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1250379`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1250405`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1255129`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1255132`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;HOLD_AMBIGUOUS;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1255137`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;NO_VALIDATED_MAPPING;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1255148`: Other Protein Target, empty, []; предложения Cytokines; HOLD_NO_ADMISSION;HOLD_EVIDENCE;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1255160`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1275217`: Other Protein Target, empty, []; предложения Chemokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1275219`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Multifunctional (Transferase; Hydrolase); HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1275223`: Other Protein Target, generic, ["Other protein targets"]; предложения Heat shock proteins; HOLD_NO_ADMISSION;CONFLICTING_EVIDENCE;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1287622`: Other Protein Target, empty, []; предложения Methyllysine reader proteins; HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1287625`: Other Protein Target, empty, []; предложения Methyllysine reader proteins; HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1287626`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;FUNCTION_HOLD;HOLD;RF102_FLAGS;GOLD_READ.
- `CHEMBL1293205`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1293206`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;UNREVIEWED_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1293230`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1293256`: Other Protein Target, empty, []; предложения Cytokines | Growth factors; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1293286`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1293289`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1293302`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1293304`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1293317`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1293319`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;PROPOSE;PROPOSAL_PENDING;RF102_PARENT_HOLD;GOLD_READ.
- `CHEMBL1293321`: Other Protein Target, empty, []; предложения RNA-binding proteins (RBPs); HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1641353`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1641359`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1649052`: Other Protein Target, empty, []; предложения Chemokines; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;GOLD_READ.
- `CHEMBL1649058`: Other Protein Target, empty, []; предложения Growth factors; HOLD_NO_ADMISSION;HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1649060`: Receptor, empty, []; предложения G protein-coupled receptors; HOLD_NO_ADMISSION;NAME_EXCLUDED;NAME_EXCLUDED;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL1667666`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Hydrolase; HOLD_NO_ADMISSION;EVIDENCE_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL1671611`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL2111`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Translocase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_PARENT_HOLD;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL2169735`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL3039`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Translocase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_PARENT_HOLD;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL3225`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL3522`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL3600279`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Transferase; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL3687`: Enzyme, unresolved, ["Unresolved enzyme subclass"]; предложения Oxidoreductase; HOLD_NO_ADMISSION;FORM_HOLD;HOLD;RF102_FLAGS;GOLD_READ;RF103_ADMISSION_DENIED.
- `CHEMBL3817718`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;CASE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL4745`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;DECISION_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL5132`: Ion Channel, empty, []; предложения Voltage-gated ion channels; HOLD_NO_ADMISSION;CASE_HOLD;HOLD;OUTSIDE_RF101;GOLD_READ.
- `CHEMBL5291533`: Transporter, unresolved, ["Unresolved transporter subclass"]; предложения SLC; HOLD_NO_ADMISSION;LOCAL_PROPOSAL;PROPOSAL_PENDING;RF115_NOT_FROZEN;SUBCLASS_DRIFT;REPLAY_SLC_NOT_ADMITTED.

## Остаток

- Все 3 617 ID RF-005c: `0472f10c7a59e823ec20d7c2c93a5f80d760024c1742893237d9498d022fe7b8`.
- 3 534 ID вне этой когорты: `9fdfdd061545af6a9e657fbc5236536d2c81b0cf195bd0c71c975c3ceb32e81d`.
- Поименный список остатка: `reports/evidence/target-gold-v13/rf005c-remaining.csv`.

## Ограничения

- Живые таблицы Gold/Silver в этой среде отсутствуют; независимое чтение parquet не выполнялось.
- Контрактное чтение Composite Gold 1.7.0 выполнено для 8 ID со срезом #14818.
- Для остальных 75 ID поля доказательств подкласса в артефактах не собраны; они не достраивались.
- Родитель #14790 и подзадача #14901 не закрываются этим результатом.
