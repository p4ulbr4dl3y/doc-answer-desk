---
id: s1-web-shell
owner: session-1
scope:
  - apps/web/**
  - .github/workflows/ci.yml
  - scripts/export_openapi.py
  - Makefile
  - .gitignore
  - docs/tasks/s1-web-shell.md
  - docs/adr/0030-web-app.md
  - docs/tasks/README.md
depends_on: [s1-api-ui-surface, contract-store-source-and-chunks]
status: done
dod:
  - vite-react-ts
  - typed-openapi-client
  - schema-drift-gate
  - routes-as-url-state
  - chat-with-citations
  - corpus-and-document
  - ingest-and-jobs
  - settings-and-token
  - ui-check-green
---

# s1-web-shell: каркас веб-клиента и три рабочих экрана

## Цель
Дать браузеру полноценный клиент поверх готовой HTTP-поверхности: вопрос с цитатами,
корпус с именами документов, индексация с прогрессом. Без ручных DTO и без второго
сервера: типы генерируются из `/schema/openapi.json`, `dist/` отдаёт любой статический
хостинг. Решение - ADR-0030.

## Границы
- `apps/web/`: Vite + React + TypeScript, TanStack Router/Query, Tailwind, `openapi-fetch`.
- `scripts/export_openapi.py`: схема приложения без плагинов и без сети.
- `Makefile`: `ui-deps`, `ui-types`, `ui-check`; в `make check` UI не входит.
- `.github/workflows/ci.yml`: отдельный job `web` (Node + uv, `npm ci`, drift, lint,
  typecheck, test, build).
- Не входит: раздача статики из API и SPA-fallback (отдельный шаг), Playwright,
  cookie-аутентификация, стриминг, изображения страниц.

## Решения
- **SPA, не SSR.** Локальный инструмент, токен в заголовке, SEO нет; второй процесс
  (Node) на проде не нужен.
- **URL - состояние экрана.** Сессия в пути, фильтры и окна страниц - в search params,
  типизированно (`validateSearch`), а не в памяти компонента: ссылка на цитату и F5
  работают без дополнительного кода.
- **Кэш запросов вместо глобального стора.** TanStack Query закрывает polling, курсоры и
  кэш чанков; Redux/Zustand не добавляем.
- **Типы из схемы, дрейф ловится CI.** `schema.d.ts` генерируется из приложения и
  коммитится; `make ui-check` перегенерирует и падает на diff. Изменение pydantic-схемы
  ломает сборку фронта в том же PR.
- **Токен в `localStorage`, `/me` - единственный источник прав.** Cookie-сессия и CSRF -
  отдельное решение; цитаты и ответы рендерятся как текст, без `innerHTML`.
- **`Citation.source` не показываем.** В текущем контракте это имя движка
  (`pgvector`), а не документа; имя документа берём из `/documents` и окна чанков.

## DoD
| DoD | Где |
|---|---|
| `vite-react-ts` | `apps/web/vite.config.ts`, `tsconfig.json`, `src/main.tsx`, `npm run build` |
| `typed-openapi-client` | `scripts/export_openapi.py`, `src/api/schema.d.ts`, `src/api/client.ts` |
| `schema-drift-gate` | `make ui-types`, `git diff --exit-code`, job `web` в CI |
| `routes-as-url-state` | `src/router.tsx`, `validateSearch` в `src/lib/search.ts` |
| `chat-with-citations` | `/`, `/chat/$sessionId`, `POST /ask`, `GET /sessions/{id}`, панель цитаты |
| `corpus-and-document` | `/corpus` (курсоры, `source`), `/corpus/$documentId` (окно страниц, `chunk`) |
| `ingest-and-jobs` | `/queue`: `/sources`, `POST /ingest`, polling `/jobs/{id}` |
| `settings-and-token` | `/settings`: `/info`, `/me`, ввод и сброс токена |
| `ui-check-green` | `make ui-check` (drift + lint + typecheck + test + build) |
