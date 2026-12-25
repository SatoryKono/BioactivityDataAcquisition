# Четыре метрики, V37, HOLD/REJECT (#15267)

Квалификация остаётся PENDING. Production cutover не выполнялся.
Исторический паспорт reports/evidence/15101/passport.json не переписывался
(SHA-256 3534d7150a9d2973d0641bf30109f40c8f090e44092dc24f5eb0679f37cc27ed).
Код tier() не ослаблялся. Defaults Target 3.7.0 / Composite 1.7.0 сохранены.
RF-117 только BLOCKED по RF117-LEGACY-GOLD-EXCEPTION-2026-12-23, не PASS.

## Кандидатные таблицы a4a6acb639

Прочитаны с cursor_back/15159-qualification-prep-b078 коммит a4a6acb639.
Это не UUID паспорта #15101. Синтетика не создавалась.

- Target Silver df3a296a-1664-452f-9982-87b87b844a32 v22, 10714, ключи 900e4113…
- Target Gold c78e694f-1733-454c-bfc4-70b5d50422b0 v11, 9142, ключи e0155f93…
- Composite Silver 377ffe59-f4dd-440e-b1de-b2e01414302e v0, 10714
- Composite Gold fb861691-38fc-4083-b2f9-8e4ddf25b62e v0, 10714
- профиль всех четырёх: 769fa794f0b28d768e91658d2410665ef0e0878e7926c3b386b96f55b0107716

Счёт tier() = specific / generic / empty / unresolved:

| Срез | rows | specific | generic | empty | unresolved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Target Silver | 10714 | 8637 | 272 | 745 | 1060 |
| Target Gold | 9142 | 7471 | 272 | 742 | 657 |
| Composite Silver | 10714 | 8718 | 272 | 699 | 1025 |
| Composite Gold | 10714 | 8718 | 272 | 699 | 1025 |
| Composite Gold на seed Gold ID | 9142 | 7478 | 272 | 696 | 696 |

Шаг 8 Uncharacterized proteins: Target Silver 894, Target Gold 491,
Composite 809, Composite Gold seed 9142 — 481. Все unresolved, 0 specific.

Порог 9142 считался на seed Gold ID, знаменатель Composite Gold 10714 не подменялся.

## Контроль 1000/922

Native control Target Silver eff1f50c-8415-4e63-a44a-13f23697d590 / 1000 и
Gold 1dac40ee-3f58-4740-a277-9fc34bfd13a4 / 922 отсутствуют в cloud checkout,
на origin/main и во всех просмотренных remote heads. Совпадение 1000 ключей
полного Silver native control не заменяет. Четыре метрики на срезах 1000/922
не подтверждены.

## V37

Профиль кандидата 769fa794… не равен V37 v37-offline-005 4357fa93….
Исторический Gold #15101 и source Gold v13 отсутствуют. На 979 owner ID
Target Gold iuphar_class совпал с подписанным original. Исходный
decision_status V37 не сохранён: 173 расхождения (100 APPLY resolved→unresolved,
71 APPLY resolved→requires_review, 2 HOLD resolved→requires_review).

## RF-112 и HOLD/REJECT

10 RF-112 присутствуют на кандидатном Target Gold, verdict HOLD/REJECT сохранён,
owner APPLY = 0, iuphar_class совпал. У CHEMBL2364674 и CHEMBL2364679
decision_status сменился resolved→requires_review. 131 HOLD/REJECT: iuphar_class
на Target Gold совпал с подписанным original.

## Replay 3.7.0

qualify-subclasses workflow/composite --full-cohort --bronze-date 2026-12-21
завершился exit 2: prepare local configs and data/output/bronze first.
Bronze 2026-12-21: 0/197. bronze/iuphar: NOT FOUND. Replay receipt нет.

На кандидатном Composite Gold четыре ID CHEMBL1250412, CHEMBL1628470,
CHEMBL3714706, CHEMBL3721309 имеют effective_source=channel_priority.
Это кандидат, не replay 3.7.0 и не PASS RF-117.

## Остаток

Закрывающий PR не открывается. #15230 остаётся OPEN.
