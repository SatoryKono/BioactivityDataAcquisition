---
name: "source-command-qodo-sync"
description: "Сверка AI-правил с индексом Qodo. Выбирай, когда просят сверить AI-правила с Qodo или выполнить /qodo-sync. Не используй для ревью diff или post-change."
---

# source-command-qodo-sync

Use this skill when the user asks to run the migrated source command `qodo-sync` or asks to compare AI rules with the Qodo index.

## Command Template

Канон:

- `AGENTS.md`
- `docs/00-project/RULES.md`
- `docs/01-requirements/REQUIREMENTS.md`
- `docs/02-architecture/decisions/`

Следуй `docs/00-project/ai/rules/windsurf/workflows/qodo-sync.md`. Поле `auto_execution_mode` игнорируй.

Текст после `/qodo-sync` в промпт не подставляется.

<!-- bioetl:managed-cursor-command -->
