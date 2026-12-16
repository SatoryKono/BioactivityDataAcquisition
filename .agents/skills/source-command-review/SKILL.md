---
name: "source-command-review"
description: "Явный вызов /review. Не выбирай по просьбе посмотреть изменения или проверить diff: для этого есть py-audit-bot."
disable-model-invocation: true
---

# source-command-review

Use this skill only when the user explicitly invokes `/review`. A general request to inspect the current diff selects `py-audit-bot` instead.

## Command Template

Канон:

- `AGENTS.md`
- `docs/00-project/RULES.md`
- `docs/01-requirements/REQUIREMENTS.md`
- `docs/02-architecture/decisions/`

Выполни skill `py-audit-bot` (`.codex/skills/py-audit-bot/SKILL.md`) по текущему diff. Текст после `/review` в промпт не подставляется.

Не копируй чеклист из Windsurf или Devin workflow. Процедура ревью — этот skill.

Ответ: blocker / warning / note, с путём и конкретным исправлением. Текст GitHub review — на русском.

<!-- bioetl:managed-cursor-command -->
