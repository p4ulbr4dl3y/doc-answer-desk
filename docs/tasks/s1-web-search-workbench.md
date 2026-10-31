---
id: s1-web-search-workbench
owner: session-1
scope:
  - apps/web/src/routes/SearchScreen.tsx
  - apps/web/src/routes/SearchScreen.test.tsx
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/api/types.ts
  - apps/web/src/router.tsx
  - apps/web/src/lib/search.ts
  - apps/web/src/lib/search.test.ts
  - apps/web/src/components/AppLayout.tsx
  - docs/tasks/s1-web-search-workbench.md
depends_on: [s1-web-test-harness]
status: planned
dod:
  - search-client
  - search-screen
  - params-in-url
  - score-kind-badges
  - e2e-search-to-chat
---

# s1-web-search-workbench: поиск без ожидания LLM

## Зачем

`POST /search` уже работает (`apps/api/src/ocrrag_api/app.py:433`) и отдаёт ранжированные чанки с
`score_kind`, но в `apps/web/src/api/client.ts` его нет, а экрана поиска не существует. Пользователь
платит 45 секундами ответчика за вопрос, на который retrieval отвечает мгновенно - и не видит, что
именно нашлось.

## Границы

- Входит: клиентский вызов, экран, контролы `k`/`candidates`/`max_per_document`, фильтр по
  `document_ids`, бейджи `score_kind`, переходы «открыть страницу» и «спросить по фрагментам».
- Не входит: семантический парсинг запроса, сохранённые поиски, `attrs`-фильтр (фаза 4).

## Решения

- **Параметры в URL**, а не в состоянии компонента: остальные экраны уже так живут
  (`validateSearch` в `src/lib/search.ts`), ссылка «вот этот поиск» должна открываться.
- **`score_kind` показывается как есть.** `cosine`, `bm25`, `rrf`, `rerank` несравнимы между
  собой (`types.py:230`), поэтому бейдж называет вид скора, а не «релевантность 0.94».
- **«Спросить по фрагментам»** передаёт `document_ids` найденных документов в `/chat`, а не текст
  чанков: контекст остаётся серверным.
- **Текст чанка показывается целиком.** Префикс contextualizer не отделяем: ADR-0016 сознательно
  вклеил его в `text`, и эвристика по `\n\n` была бы догадкой.

## DoD

| DoD | Где |
|---|---|
| `search-client` | `client.ts`: `search(body)`, типы `SearchHit`/`SearchResponse` |
| `search-screen` | `SearchScreen.tsx`, маршрут `/search` в `router.tsx`, пункт в `AppLayout` |
| `params-in-url` | `lib/search.ts`: `searchSearch` (`q`, `k`, `candidates`, `max_per_document`, `docs`) |
| `score-kind-badges` | бейдж вида скора в карточке; unit на форматирование |
| `e2e-search-to-chat` | Playwright: запрос → результат → «спросить» → `/chat` с фильтром |
