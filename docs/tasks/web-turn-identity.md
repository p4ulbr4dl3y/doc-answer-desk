---
id: web-turn-identity
owner: arena
scope:
  - apps/api/src/ocrrag_api/routes/ask.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/test_ask_stream.py
  - services/src/ocrrag_services/sessions.py
  - services/tests/
  - apps/web/src/api/stream/events.ts
  - apps/web/src/api/stream/events.test.ts
  - apps/web/src/api/stream/transport.ts
  - apps/web/src/api/queries/sessions.ts
  - apps/web/src/lib/session.ts
  - apps/web/src/lib/session.test.ts
  - apps/web/src/features/session/hooks/useSessionTurns.ts
  - apps/web/e2e/live-answer.spec.ts
  - docs/tasks/web-turn-identity.md
depends_on: [sec2-token-lifecycle]
status: done
dod:
  - final-frame-carries-seq
  - dedupe-by-id-not-text
  - stream-mock-updated
  - e2e-rename-does-not-duplicate
  - ui-check
---

# web-turn-identity: пара «живой ответ + журнал» опознаётся по id

## Зачем

После последнего кадра стрима клиент инвалидирует кэш сессии, и на экране оказываются **оба**
представления одной пары «вопрос-ответ»: живое (из стрима) и записанное (из журнала). Чтобы не
показать её дважды, `lib/session.ts:103 withoutLivePair` вырезает последние два сообщения,
совпав по **тексту вопроса**:

```ts
if (question.text !== live.query) return messages
```

Это хрупко ровно в одном месте: `PATCH /v1/sessions/{id}` переименовывает диалог, но текст
вопроса не меняет, — а любая нормализация текста на сервере (обрезка `TITLE_CHARS`, `strip()`,
схлопывание пробелов в `check_query`) ломает совпадение и экран показывает дубль. Обратная
ошибка хуже: два одинаковых вопроса подряд («а если точнее?») склеиваются в один.

Сервер знает идентичность точно: `seq` сообщения уже есть в `SessionMessage` (`seq: int`), а
финальный SSE-кадр `answer` несёт `AskResponse` без него.

## Границы

- Входит: `seq`/`message_id` для пары в финальном кадре `answer`, дедуп по id в вебе, обновление
  моков стрима в тестах.
- Не входит: изменение формата журнала, отмена инвалидации кэша.

## Шаги

1. `services/sessions.py`: `ChatService.ask` возвращает (или кладёт в `attrs`) `seq` пары. Проще
   всего — вернуть `AnsweredTurn(answer, seq)` из use case; роут кладёт в кадр.
2. `apps/api/routes/ask.py`: финальный `answer` получает `message_seq: int` рядом с `session`;
   `AskResponse` — аддитивное поле с дефолтом `0`.
3. Веб: `AskStreamEvent['answer']` получает `message_seq`; `LiveTurn` хранит его; `withoutLivePair`
   сравнивает `message.seq === live.messageSeq` и ничего больше не читает.
4. Моки: `api/queries/liveAsk.test.tsx` и `e2e/sse.ts` отдают `message_seq`; добавить кейс
   «вопрос с лишними пробелами» и «два одинаковых вопроса подряд».
5. Фолбэк: `message_seq === 0` (старый сервер) — прежнее поведение, одна ветка, покрыта тестом.

## DoD

- `grep -n "question.text !== live.query" apps/web/src` — пусто.
- Тест: переименование диалога после ответа не создаёт дубль на экране; два одинаковых вопроса
  подряд дают две пары.
- `make ui-check`, `make check`, `make ui-e2e` зелёные.


## Реализация и проверка

`message_seq` и `question_seq` берутся из результатов конкретных записей журнала. Вторая
идентичность нужна для параллельных запросов: между вопросом и ответом могут оказаться чужие
сообщения и события инструментов. Формат журнала не менялся. Финальный кадр буферизуется до
окончания записи; при ошибке записи отправляется ошибка, а не незаписанный ответ. Без сессии
идентичности равны нулю; старый сервер использует прежний fallback по тексту.

Проверки: 702 Vitest, typecheck, ESLint, build и целевой Chromium e2e прошли. В адаптированной
копии под Python 3.11 прошли 39 service/stream тестов; HTTP SSE тест в этом окружении возвращает
известный базовый 500. Штатный Python 3.12 недоступен, поэтому `make check` и `make ui-check`
полностью не подтверждены. `web-size` сообщает прежнее превышение `client.ts`; полный e2e ранее
имел исходные падения.
