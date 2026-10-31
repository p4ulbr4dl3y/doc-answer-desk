---
id: s1-web-scoped-chat
owner: session-1
scope:
  - apps/web/src/components/Composer.tsx
  - apps/web/src/components/DocumentPicker.tsx
  - apps/web/src/routes/NewChatScreen.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/lib/search.ts
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - docs/tasks/s1-web-scoped-chat.md
depends_on: [s1-web-search-workbench]
status: planned
dod:
  - at-picker
  - filter-chips
  - strict-mode
  - api-max-per-document
  - e2e-scoped-ask
---

# s1-web-scoped-chat: вопрос по выбранным документам

## Зачем

`AskRequest` принимает `document_ids`, `k` и `candidates` (`apps/api/src/ocrrag_api/schemas.py:66`),
`POST /ask` строит `StoreFilter` (`app.py:412`), но UI не отправляет ничего из этого. Вопрос всегда
идёт по всему корпусу, хотя хранилище умеет сужать поиск.

## Границы

- Входит: пикер `@`, чипы выбранных документов, строгий режим, `k`/`candidates` в поповере,
  «спросить по выбранным» из корпуса.
- Не входит: фильтр по тегам (фаза 4), сохранение фильтра в журнал сессии (фаза 3),
  автодополнение по сущностям внутри текста.

## Решения

- **Пикер строится по уже загруженному списку документов.** Отдельный роут поиска документов не
  нужен: `GET /documents` отдаёт имя и `document_id`, а корпус на экране уже есть.
- **Фильтр живёт в URL**, как и остальное состояние экрана: `?docs=<id>,<id>&k=20`.
- **Строгий режим - это `document_ids`, а не постфильтрация ответа.** Если документов нет, режим
  выключен: пустой фильтр в API означает «весь корпус».
- **`max_per_document` добавляется в `AskRequest`** для симметрии с `SearchRequest`; поле
  аддитивное, без бампа порта (ADR-0035).

## DoD

| DoD | Где |
|---|---|
| `at-picker` | `Composer.tsx` + `DocumentPicker.tsx`: `@` открывает список, Esc закрывает |
| `filter-chips` | чипы над полем ввода, удаление чипа обновляет URL |
| `strict-mode` | переключатель в поповере настроек запроса; `document_ids` уходит в `/ask` |
| `api-max-per-document` | `AskRequest.max_per_document`, тест границ в `apps/api/tests/` |
| `e2e-scoped-ask` | Playwright: вопрос по 2 документам, в ответе только их цитаты |
