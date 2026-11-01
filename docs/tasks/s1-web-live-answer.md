---
id: s1-web-live-answer
owner: session-1
scope:
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/api/stream.ts
  - apps/web/src/api/stream.test.ts
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/Answer.test.tsx
  - apps/web/src/components/Chat.tsx
  - apps/web/src/components/Composer.tsx
  - apps/web/src/components/LiveSteps.tsx
  - apps/web/src/components/LiveSteps.test.tsx
  - apps/web/src/components/SessionHeader.tsx
  - apps/web/src/lib/steps.ts
  - apps/web/src/routes/NewChatScreen.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/e2e/live-answer.spec.ts
  - apps/web/e2e/scoped-chat.spec.ts
  - apps/web/e2e/search.spec.ts
  - apps/web/e2e/sse.ts
  - docs/tasks/s1-web-live-answer.md
depends_on: [s1-api-sse, s1-web-scan-viewer]
status: done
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
  Отказ `403` показывается текстом и оставляет черновик имени открытым: «не сохранилось» не значит
  «сохранилось под прежним именем молча».
- **Поток отдаёт предпросмотр, ответ - истину.** `LiveTurn` хранит и накопленный текст, и финальный
  `AskResponse`; победивший ход инвалидирует сессию, а экран прячет её последнюю пару, пока живой ход
  на виду (`withoutLivePair`). Совпадение проверяется по тексту вопроса, а не по позиции.
- **Первый вопрос стримится на главной, переход - после ответа.** `NewChatScreen` показывает живой
  ход, и только затем уводит в `/chat/<id>`: иначе состояние потока терялось бы при размонтировании.
- **Отмена возвращает вопрос в поле.** `AbortController.abort()` очищает предпросмотр и не считается
  ошибкой; текст вопроса восстанавливается, чтобы его не набирали заново.

## DoD

| DoD | Где |
|---|---|
| `stream-reader` | `api/stream.ts`: парсер `data:` строк, `AbortSignal`, unit на неполный чанк, `\r\n`, комментарии и отмену |
| `live-stepper` | `LiveSteps.tsx`: шаги, свёртка в метаданные, раскрытие просмотренных фрагментов; хранимые шаги показывает `lib/steps.ts` |
| `token-render` | текст ответа появляется по дельтам, нумерация стабильна по мере генерации |
| `cancel` | кнопка «Стоп» (`aria-label` «Остановить ответ») и размонтирование отменяют поток; e2e проверяет, что после отмены не приходит ни одного обновления |
| `session-rename-delete` | `SessionHeader.tsx`: инлайн-заголовок, `PATCH`, `DELETE`, 403 показывается как ошибка, а не как «удалено» |
| `e2e-stream-steps` | Playwright: шаги видны до ответа, отмена прекращает поток |
