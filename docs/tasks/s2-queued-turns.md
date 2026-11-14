---
id: s2-queued-turns
owner: session-2
scope:
  - services/src/ocrrag_services/jobs/model.py
  - services/src/ocrrag_services/jobs/journal.py
  - services/src/ocrrag_services/jobs/journal_delta.py
  - services/src/ocrrag_services/jobs/store.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/src/ocrrag_services/jobs/turns.py
  - services/src/ocrrag_services/jobs/__init__.py
  - services/src/ocrrag_services/sessions.py
  - services/tests/test_jobs_turns.py
  - services/tests/test_jobs_journal.py
  - services/tests/test_job_units.py
  - apps/api/src/ocrrag_api/routes/ask.py
  - apps/api/src/ocrrag_api/routes/common.py
  - apps/api/src/ocrrag_api/routes/errors.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/wiring.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/test_ask_stream.py
  - apps/worker/src/ocrrag_worker/__main__.py
  - apps/web/src/api/client.ts
  - apps/web/src/api/stream.ts
  - apps/web/src/api/stream/transport.ts
  - apps/web/src/api/queries/sessions.ts
  - apps/web/src/api/queries/liveAsk.test.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/routes/SessionScreen.test.tsx
  - docs/adr/0117-a-turn-is-a-job.md
  - docs/tasks/s2-queued-turns.md
depends_on: [s1-session-turn-closure]
status: done
dod:
  - turn-survives-the-tab
  - reload-joins-a-running-turn
  - reload-resumes-the-wait-where-it-was
  - stop-reaches-the-server
  - one-turn-per-dialogue
  - interrupted-turn-is-closed-not-replayed
  - foreign-turn-is-not-stoppable
---

# s2-queued-turns: ответ принадлежит диалогу, а не вкладке

## Зачем

Ход диалога жил в HTTP-соединении: уход со экрана, перезагрузка или закрытая вкладка
убивали ответ, вопрос оставался в журнале без ответа, а с другого устройства узнать про
ход было неоткуда. `s1-session-turn-closure` научил ход закрываться, но работа всё ещё
принадлежала тому, кто её смотрит.

## Решение

Ход с диалогом — задача очереди `kind: ask` (ADR-0117). Вопрос без сессии остаётся
встроенным: его некуда записать.

- **Задача вместо запроса.** `POST /ask/stream` с `session` создаёт `AskTurn` в леджере до
  первого кадра; ответ — наблюдатель над задачей. Финальный кадр строится из журнала, а не
  из модели, поэтому живой и перечитанный ответ совпадают.
- **Вопрос раньше модели.** `ChatService.ask` получает `on_question`; `run_turn` пишет
  `turn_question_seq`, и оборванный ход закрывается (`Interrupted`/`Cancelled`) без
  повторного вопроса.
- **Наблюдение не отменяет и не начинает с нуля.** Обрыв потока — отписка.
  `GET /ask/stream?session=` (404, если ничего не идёт) присоединяется к идущему ходу и
  первым делом отдаёт то, что подписчик пропустил: пройденные шаги и написанный текст
  (`TurnWatch.join`, снапшот и подписка без `await` между ними). Часы ожидания экран берёт
  из `ts` вопроса в журнале: перезагрузка показывает реально прошедшее время, а не ноль.
- **Стоп — отдельное действие.** `POST /ask/stop` → `{cancelled}`; право `ask`, владелец
  проверяется, чужой диалог — `false`/404 без 403-оракула.
- **Один ход на диалог** (`TurnRunning` → 409) и отдельный бюджет `MAX_PENDING_TURNS = 16`.

## DoD

| Проверка | Где |
| --- | --- |
| `turn-survives-the-tab` | `test_a_question_asked_with_nobody_watching_gets_its_answer` |
| `reload-joins-a-running-turn` | `liveAsk.test.tsx: a turn joined after a reload`, `test_ask_stream.py: test_a_reloaded_screen_hears_the_steps_it_missed` |
| `reload-resumes-the-wait-where-it-was` | `liveAsk.test.tsx: counts the wait from the question, not from the reload`, `SessionScreen.test.tsx: joins a turn a reload finds still unanswered` |
| `stop-reaches-the-server` | `liveAsk.test.tsx: a stop` |
| `one-turn-per-dialogue` | `test_a_dialogue_asks_one_question_at_a_time` |
| `interrupted-turn-is-closed-not-replayed` | `test_an_interrupted_turn_is_closed_and_not_asked_again` |
| `foreign-turn-is-not-stoppable` | `test_a_foreign_dialogue_cannot_be_stopped_or_watched` |
| `a-follower-survives-a-missing-watch` | `test_a_turn_running_on_another_node_is_followed_through_the_ledger`, `test_a_follower_whose_frames_stopped_waits_for_the_ledger` |
| `a-slow-follower-is-told-its-stream-ended` | `test_a_follower_that_cannot_keep_up_learns_that_its_stream_ended` |
| `a-turn-that-cannot-write-its-answer-is-still-closed` | `test_a_failed_turn_says_so_in_the_dialogue` |
| `one-question-at-a-time-on-every-transport` | `test_a_buffered_question_waits_for_the_turn_in_flight` |
| `a-reload-refetches-the-journal-once` | `liveAsk.test.tsx: says nothing when no turn is in flight, and re-reads the journal once` |
| `the-join-is-remembered-per-dialogue` | `SessionScreen.test.tsx: joins the next dialogue even when its question has the same number` |

## Что осталось

- Таблица ходов в pg (`jobs/pg_schema.py`) и миграция alembic — отдельным ADR: леджер
  задач уже живёт в двух бэкендах, ход просто переиспользует его.
- Индикатор «в работе» в списке диалогов (`RecentDialogs`) — нужен `active_turn` в
  `SessionInfo`, сейчас экран узнаёт о ходе, только открыв диалог.
- Старый встроенный поток для хода с диалогом удалён; `POST /ask` (без стрима) для
  сессионного вопроса теперь буферизует тот же ход.

## Известные дефекты (разведка 2026-11-14)

Найдены разведкой по коду, не исправлены — нужны отдельные задачи:

- **pg: один ход на диалог держится только на process-local lock** (`turns.py:244`):
  `pg.admit` не проверяет `session_id`, две реплики API принимают два хода. Нужен
  уникальный частичный индекс по активным `kind=ask`.
- ~~**pg: sweeper не закрывает журнал хода** (`cluster.py:55`): после `reset_interrupted`
  вопрос остаётся без окончания до рестарта процесса с `chat=`.~~ — исправлено,
  `s2-turn-orphans`.
- ~~**`_close_orphan_turns` читает не весь леджер** (`turns.py:335`, `MAX_JOBS=100`).~~ —
  исправлено, `s2-turn-orphans`.
- **Кросс-нодовый подписчик не видит шагов**: реплея из журнала нет, только `AnswerCompleted`.
- **`admit` без компенсации**: отказ `forget_overflow` после вставки оставляет ход в очереди
  при 500 у клиента.
- **Frontend**: `'stopped'` кладётся поверх уже пришедшего ответа; «Повторить» у
  присоединённого хода отправляет attach-body без `k`/документов/эскалации; после reload в
  глубоком проходе теряется `firstRefusal`; реплей режет голову на 4000 символов (дырка в
  середине превью); часы глубокого прохода после reload стартуют с нуля; `role="status"` не
  объявляет смену стадии.
