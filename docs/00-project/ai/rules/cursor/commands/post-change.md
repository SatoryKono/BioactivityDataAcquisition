---
description: Чеклист post-change по bioetl-post-change и POST_CHANGE_VALIDATION, без второго чеклиста. Выбирай после правок, перед PR или когда спрашивают, что проверить после изменения, включая зеркала и инвентари. Не используй для локальных гейтов перед коммитом.
---

Канон:

- `AGENTS.md`
- `docs/00-project/RULES.md`
- `docs/01-requirements/REQUIREMENTS.md`
- `docs/02-architecture/decisions/`

Выполни skill `bioetl-post-change` (`docs/00-project/ai/grok/skills/bioetl-post-change/SKILL.md`). Политика: `docs/00-project/ai/agents/policy/POST_CHANGE_VALIDATION.md`.

Текст после `/post-change` в промпт не подставляется. Не заводи второй чеклист.

<!-- bioetl:managed-cursor-command -->
