---
id: s1-session-turn-closure
owner: session-1
scope:
  - services/src/ocrrag_services/sessions.py
  - services/tests/test_sessions.py
  - apps/api/src/ocrrag_api/routes/ask.py
  - apps/web/src/api/queries/sessions.ts
  - apps/web/src/api/queries/liveAsk.test.tsx
  - apps/web/src/components/Chat.tsx
  - apps/web/src/components/Chat.test.tsx
  - apps/web/src/components/TurnNotice.tsx
  - apps/web/src/features/session/hooks/useSessionTurns.ts
  - apps/web/src/features/session/hooks/useSessionTurns.test.tsx
  - apps/web/src/lib/errors.ts
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/routes/SessionScreen.test.tsx
  - docs/tasks/s1-session-turn-closure.md
depends_on: [s1-api-sessions, s1-web-live-answer]
status: done
dod:
  - no-empty-dialogue
  - closed-turn-on-stop
  - closed-turn-on-failure
  - preflight-reads-only
  - turn-notice-retry
  - strictmode-abort-guard
---

# s1-session-turn-closure: ход всегда закрывается

## Зачем

Диалог открывался пустым, а вопрос оставался без ответа навсегда. Причин было три:

1. `routes/ask._check_preconditions` создавал сессию до первого байта ответа
   (`ChatService._ensure_session`). Обрыв запроса в этом окне оставлял журнал из одного
   заголовка — пустой диалог в списке.
2. `ChatService.ask` писал вопрос, но не закрывал ход, если ответчик падал: закрывающую
   запись писал адаптер (`_finalize_failed_turn`, удалён в этом таксе) и только для SSE. Отмена (кнопка «Стоп»,
   уход со экрана, закрытая вкладка) не писала ничего — вопрос висел вечно. В локальном
   журнале такие ходы есть (снимки `data/sessions/551b0f15-*.jsonl`, `76f5bcdf-*.jsonl`
   из той сессии; в репозитории их уже нет).
3. В dev `StrictMode` монтирует экран дважды: cleanup `useLiveAsk` абортил только что
   запущенный вопрос, а `incomingFired` не давал задать его снова. Первый вопрос с
   `NewChatScreen` умирал в dev каждый раз.

## Решение

- **Preflight только читает.** `ChatService.check_session` проверяет владельца и индекс,
  ничего не создавая; для нового id проверять нечего.
- **Ход закрывается там, где живёт журнал.** `ChatService.ask` оборачивает открытие сессии и
  запись вопроса в `CancelScope(shield=True)` (создание сессии + вопрос = один шаг для
  читателя), а на отмену и на `OcrRagError` пишет `AssistantMessage(text="", attrs.error=<код>,
  attrs["ocrrag.question_seq"])`. Код отмены — `Cancelled`, он же отличает остановку от сбоя.
- **Экран говорит, что случилось.** `TurnNotice` печатает причину по коду и предлагает
  «Повторить вопрос» для сбоя; для остановки кнопки нет — вопрос уже в журнале, и повтор
  напечатал бы его дважды. Вопрос без ответа (старые журналы, гонка) читается тем же блоком.
- **Стоп не теряет вопрос.** `useLiveAsk.cancel` замораживает ход в фазе `stopped` и
  перечитывает диалог; `useSessionTurns` отдаёт экран журналу, как только в нём появилась
  закрывающая запись, — превью и запись не показываются одновременно.
- **Abort на unmount ждёт микротаск.** Реальный уход со экрана отменяет ход, двойной mount
  `StrictMode` — нет.

## DoD

| Проверка | Где |
| --- | --- |
| `no-empty-dialogue` | `test_the_preflight_does_not_create_a_dialogue` |
| `closed-turn-on-stop` | `test_a_stopped_turn_is_closed_by_the_journal` |
| `closed-turn-on-failure` | `test_a_failed_turn_is_closed_with_the_code_that_ended_it` |
| `preflight-reads-only` | `test_the_preflight_refuses_a_foreign_session_without_writing` |
| `turn-notice-retry` | `Chat.test.tsx: ChatMessages unfinished turns` |
| `strictmode-abort-guard` | поведение — `apps/web/src/api/queries/sessions.ts:135-150` (abort откладывается на микрозадачу, двойной mount `StrictMode` ход не отменяет); отдельного теста нет, проверено руками |

## Что осталось

Журналы, уже испорченные до этого таска (заголовок без сообщений или вопрос без ответа), не
переписываются: журнал append-only. Первый читается как «Диалог пуст» (удаляется вручную),
второй — блоком «Ответ не получен».
