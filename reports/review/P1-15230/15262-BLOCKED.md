# 15262 [15230.5] 71 overlap #15154×#15158 и 10 RF-112 — BLOCKED

**Поток D, задача 5/10.** Родитель #15230.

## Верификация

- 71/71 физически `CONFLICT_HOLD` / `Stale owner before-state`; failed APPLY 0, admitted 0.
- D1-A rebind на V40 Gold: 171 `parent_class_drift` (`*->None`), 848 APPLY не перепривязаны.
- Причина: профиль V40 `2026.3.1/profile-gold-family-v3.1.json` не содержит reviewed OPT/Enzyme из `v37-offline-005` (42 nuclear +29 TF +100 unresolved).
- Owner APPLY требует live `effective_class == previous_class` — NULL не APPLY. 10 RF-112: причина сохранена, blocked evidence не применяется повторно.

## Почему BLOCKED

Корректный HOLD на физике — не PASS overlap. Перепривязка требует live сверки, а профиль V40 расходится с v37, на котором подписан #15101. Без отдельного решения владельца и live измерения APPLY невозможен.

## Требуется для разблокировки

1. Live `effective_class` сверка на monitoring host без переписывания реестра.
2. Решение владельца по V40 vs v37 профилю для 171 drift.
3. Только после admitted CONFLICT_HOLD 0 — закрывать.

## Вывод

Без правок — BLOCKED, зафиксирован корректный HOLD и причина drift.
