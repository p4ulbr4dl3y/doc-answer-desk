---
id: k5-case-review-fixes
owner: hackathon
scope:
  - .gitattributes
  - AGENTS.md
  - apps/api/**
  - apps/cli/**
  - apps/web/**
  - data/golden/kuznitsa-v1.jsonl
  - data/golden/kuznitsa-v2.jsonl
  - docs/API.md
  - docs/SECURITY.md
  - docs/OPEN_TASKS.md
  - docs/tasks/README.md
  - docs/tasks/k5-case-review-fixes.md
  - labs/hackathon-ii-kuznitsa/**
  - labs/win_stand.ps1
  - packages/core/**
  - packages/eval/**
  - packages/lib-answer/**
  - packages/lib-fsutil/**
  - packages/lib-layout/**
  - packages/lib-office/**
  - packages/lib-pgstate/**
  - packages/lib-storage/**
  - packages/plugin-answerer-kuznitsa/**
  - packages/plugin-answerer-plain/**
  - packages/plugin-connector-files/**
  - packages/plugin-embed-llamacpp/**
  - packages/plugin-rerank-llamacpp/**
  - packages/session-jsonl/**
  - scripts/arch_check.py
  - scripts/db_bootstrap.py
  - scripts/demo_stand.py
  - scripts/docs_check.py
  - scripts/eval_kuznitsa.py
  - services/src/ocrrag_services/quality_tickets.py
  - services/src/ocrrag_services/search_views.py
  - services/tests/**
  - tests/**
  - uv.lock
depends_on: []
status: review
dod: [unit, integration, e2e, eval, docs-check]
---

# k5: баги с живого стенда и аудит соответствия кейсу

Сессия правок по багам, найденным на стенде `f1.state3407.space`, и по аудиту соответствия
трём требованиям кейса на живых моделях (Gemma 4 E2B, Giga-Embeddings, ru-reranker-edge-150m,
pgvector).

## Что делается

- **Достоверность ответа (требование 1).** Детерминированная проверка правила замещения,
  пересказанного наоборот («X, при его отсутствии Y» как «Y, при его отсутствии X»): ремонт с
  подсказкой, иначе дословная выдержка регламента. Eval получил `must_not_match`, чтобы
  такой ответ не засчитывался. Цитата без маркера режется вокруг сказанного, лишние цитаты
  отсекаются.
- **Уточнения (требование 2).** Редкое слово названия регламента («пресейл») закрепляет
  документ, гейт развилки молчит; «затрудняюсь ответить» даёт правила по вариантам или
  эскалацию, а не тот же вопрос.
- **Служба качества (требование 3).** Приветствия, числа и попытки управлять ассистентом не
  становятся тикетами; специалист читает диалог через обращение, без доступа к чату
  сотрудника; одно разъяснение закрывает открытые обращения с тем же вопросом.
- **Интерфейс.** Цифра в чате, скролл содержания, поиска и очереди, служебный префикс в
  сниппетах, страницы `.docx` по сохранённой раскладке Word, прыжок колонки диалога.
- **Тесты и окружение.** UI e2e приведены к текущему интерфейсу и не зависят от ОС;
  `db_bootstrap.py` выдаёт права, как `db_roles.sql`; Windows: selector loop для psycopg,
  `demo.sh` без `setsid`, LF для скриптов и байтовая неизменность фикстур, UTF-8 в
  `arch_check`, тесты POSIX-прав пропускаются там, где права не применяются.

## DoD

- Unit + conformance зелёные на Linux и Windows; интеграция зелёная под ролями проекта.
- UI e2e (Playwright) зелёные.
- Golden-set v1 и v2 на живой модели не хуже `main`.

## Развёртывание

- Страницы `.docx` теперь берутся из сохранённой раскладки Word. Стенд с хранилищем в памяти
  (`demo_stand.py`) переиндексирует корпус сам при перезапуске. В pgvector документ с теми же
  байтами повторно не индексируется (дедупликация по хешу), поэтому после выкладки для каждого
  `.docx` нужен `POST /v1/documents/{id}/reread` («Распознать заново» в UI): он заново
  разбирает исходник. `…/reindex` не поможет - он перенарезает уже сохранённые страницы.
  Ручные правки страниц этих документов, если были, `reread` не трогает, и они остаются на
  старой нумерации - их стоит проверить.
- nginx перед стендом (`:8001`) должен пропускать загрузки до лимита приложения:
  `client_max_body_size 66m;` (как в `apps/web/nginx.conf`). Ответ 413 без конверта
  приложения UI теперь называет прямо: ограничение прокси, а не размер файла.
