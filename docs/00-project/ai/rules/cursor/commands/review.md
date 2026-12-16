---
description: Ревью текущего diff через py-audit-bot, без применения исправлений. Выбирай, когда просят посмотреть текущие изменения, проверить diff, найти замечания или выполнить /review. Не используй для плана правок и не подменяй post-change.
---

Канон:

- `AGENTS.md`
- `docs/00-project/RULES.md`
- `docs/01-requirements/REQUIREMENTS.md`
- `docs/02-architecture/decisions/`

Выполни skill `py-audit-bot` (`.codex/skills/py-audit-bot/SKILL.md`) по текущему diff. Текст после `/review` в промпт не подставляется.

Не копируй чеклист из Windsurf или Devin workflow. Процедура ревью — этот skill.

Ответ: blocker / warning / note, с путём и конкретным исправлением. Текст GitHub review — на русском.

<!-- bioetl:managed-cursor-command -->
