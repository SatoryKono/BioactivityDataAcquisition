---
name: "source-command-post-change"
description: "Явный вызов /post-change. Не выбирай по вопросу, что проверить после правки: для этого есть bioetl-post-change."
disable-model-invocation: true
---

# source-command-post-change

Use this skill only when the user explicitly invokes `/post-change`. A general request about checks after a change selects `bioetl-post-change` instead.

## Command Template

Канон:

- `AGENTS.md`
- `docs/00-project/RULES.md`
- `docs/01-requirements/REQUIREMENTS.md`
- `docs/02-architecture/decisions/`

Выполни skill `bioetl-post-change` (`docs/00-project/ai/grok/skills/bioetl-post-change/SKILL.md`). Политика: `docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md`.

Текст после `/post-change` в промпт не подставляется. Не заводи второй чеклист.

<!-- bioetl:managed-cursor-command -->
