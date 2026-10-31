---
id: s1-web-live-answer
owner: session-1
scope:
  - apps/web/src/api/stream.ts
  - apps/web/src/api/stream.test.ts
  - apps/web/src/components/LiveSteps.tsx
  - apps/web/src/components/LiveSteps.test.tsx
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/Chat.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/answer.test.ts
  - docs/tasks/s1-web-live-answer.md
depends_on: [s1-api-sse, s1-web-scan-viewer]
status: planned
dod:
  - stream-reader
  - live-stepper
  - token-render
  - cancel
  - session-rename-delete
  - e2e-stream-steps
---

# s1-web-live-answer: видимый ход агента

## Зачем

`Composer.tsx:18` показывает «Ищу ответ… N с» - единственный сигнал на 45 секунд работы агента.
Шаги уже приходят в потоке, `Answer.steps` уже в контракте, переименование и удаление диалога уже в
API: остаётся показать их человеку.

## Границы

- Входит: чтение SSE через `fetch`-поток, живая гармошка шагов, потоковый текст ответа, отмена,
  переименование и удаление диалога, инспектор просмотренных фрагментов.
- Не входит: переподключение с продолжением, правка вопроса, ветвление диалога, экспорт.

## Решения

- **Шаги сворачиваются в строку после завершения.** Во время хода видно «Шаг 2: поиск … → 4
  фрагмента», после - «Проверено 12 фрагментов в 2 шага · 3.4 с»; разворачивается по клику, включая
  фрагменты, не попавшие в финальные цитаты.
- **Дельты рендерятся как текст без «умной» разметки.** Маркеры `[chunk_id]` превращаются в номера
  тем же `lib/answer.ts`, что и раньше; `truncated` и `refused` теперь читаются из полей `Answer`,
  а регулярка по тексту остаётся только запасным путём для старых сессий.
- **Отмена - кнопка и размонтирование.** Оба пути зовут `AbortController.abort()`; тест проверяет,
  что после отмены не приходит ни одного обновления состояния.
- **Удаление диалога требует подтверждения и уводит на `/`.** Переименование - инлайн, без модалки.

## DoD

| DoD | Где |
|---|---|
| `stream-reader` | `api/stream.ts`: парсер `data:` строк, `AbortSignal`, unit на неполный чанк |
| `live-stepper` | `LiveSteps.tsx`: шаги, свёртка в метаданные, раскрытие `seen_hits` |
| `token-render` | текст ответа появляется по дельтам, нумерация стабильна по мере генерации |
| `cancel` | кнопка «Стоп» и размонтирование отменяют поток |
| `session-rename-delete` | инлайн-заголовок, `PATCH`, `DELETE`, 403 показывается как ошибка, а не как «удалено» |
| `e2e-stream-steps` | Playwright: шаги видны до ответа, отмена прекращает поток |
