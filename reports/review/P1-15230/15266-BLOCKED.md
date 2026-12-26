# 15266 [15230.9] Остаток RF-005: 43 Gold и 1572 Silver-only — BLOCKED

**Поток D, задача 9/10.** Родитель #15230, перенесено из #15156, вариант B ADR-068 1.3.0 только для кандидата 4.0.0/2.0.0.

## Верификация

- 43 Gold: present 43, filled 43.
- 1572 Silver: filled 1569 seed /1568 composite; null 3 seed (CHEMBL3390824,5500294,5500295)/4 composite.
- Ожидания реестров, не прирост specific: 43 Gold — 22 сохранить/20 fallback/1 mapped; 1572 — 1141/148/269/11/3 incomplete identity.
- Манифест `c657d5d3878d4496236aa57cee28058c17e86add906a506ecdd83ce189b2eac7`, fallback только при полном ключе компонента и неизвестном родителе, `Uncharacterized proteins` не в specific.

## Почему BLOCKED

Нельзя ослаблять `target_candidate_policy.py` tier/specific. Fallback только по полному ключу — 3/4 null остаются incomplete identity, не PASS всего issue. Исторические 505/484/3 — только агрегат.

## Требуется для разблокировки

1. Закрепить входы #15258, повторно измерить 43/1572 на финальном SHA с проверкой границ CHEMBL5500294/5500295/3390824/2065/6067278/2669.
2. Достичь 1572/1572 present + корректный fallback — только тогда закрывать.

## Вывод

Без правок — BLOCKED, 3/4 null остаются.
