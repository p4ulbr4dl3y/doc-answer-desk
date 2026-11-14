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
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/pg_schema.py
  - services/src/ocrrag_services/jobs/pg_sql.py
  - services/src/ocrrag_services/turn_endings.py
  - services/src/ocrrag_services/turn_steps.py
  - services/src/ocrrag_services/sessions.py
  - services/tests/test_jobs_turns.py
  - services/tests/test_jobs_journal.py
  - services/tests/test_job_units.py
  - apps/api/src/ocrrag_api/routes/ask.py
  - apps/api/src/ocrrag_api/routes/common.py
  - apps/api/src/ocrrag_api/routes/errors.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/ask_schemas.py
  - apps/api/src/ocrrag_api/audit.py
  - apps/api/src/ocrrag_api/wiring.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/test_ask_stream.py
  - apps/worker/src/ocrrag_worker/__main__.py
  - apps/web/src/api/client.ts
  - apps/web/src/api/http.ts
  - apps/web/src/api/stream.ts
  - apps/web/src/api/stream/transport.ts
  - apps/web/src/api/queries/sessions.ts
  - apps/web/src/lib/session.ts
  - apps/web/src/lib/escalation.ts
  - apps/web/src/lib/errors.ts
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
  Буферизованный `POST /ask` (без стрима) отвечает внутри запроса и строки в леджере не
  пишет, поэтому диалог на время ответа держит процесс (`TurnQueue.inline_turn`, тот же
  `_turn_lock`, что у `submit_turn`): второй вопрос с любого транспорта этой реплики
  получает 409. С другой реплики буферизованный ход не виден — кому нужен наблюдаемый и
  останавливаемый ход, тот спрашивает через `POST /ask/stream`.

## DoD

| Проверка | Где |
| --- | --- |
| `turn-survives-the-tab` | `test_a_question_asked_with_nobody_watching_gets_its_answer` |
| `reload-joins-a-running-turn` | `liveAsk.test.tsx: a turn joined after a reload`, `test_ask_stream.py: test_a_reloaded_screen_hears_the_steps_it_missed` |
| `reload-resumes-the-wait-where-it-was` | `liveAsk.test.tsx: counts the wait from the question, not from the reload`, `SessionScreen.test.tsx: joins a turn a reload finds still unanswered` |
| `stop-reaches-the-server` | `liveAsk.test.tsx: a stop` |
| `one-turn-per-dialogue` | `test_a_dialogue_asks_one_question_at_a_time` |
| `interrupted-turn-is-closed-not-replayed` | `test_an_interrupted_turn_is_closed_and_never_asked_again` |
| `foreign-turn-is-not-stoppable` | `test_a_foreign_dialogue_cannot_be_stopped_or_watched` |
| `a-follower-survives-a-missing-watch` | `test_a_turn_running_on_another_node_is_followed_through_the_ledger`, `test_a_follower_whose_frames_stopped_waits_for_the_ledger` |
| `a-slow-follower-is-told-its-stream-ended` | `test_a_follower_that_cannot_keep_up_learns_that_its_stream_ended` |
| `a-turn-that-cannot-write-its-answer-is-still-closed` | `test_a_failed_turn_says_so_in_the_dialogue` |
| `one-question-at-a-time-on-every-transport` | `test_a_buffered_question_waits_for_the_turn_in_flight` |
| `a-reload-refetches-the-journal-once` | `liveAsk.test.tsx: says nothing when no turn is in flight, and re-reads the journal once` |
| `the-join-is-remembered-per-dialogue` | `SessionScreen.test.tsx: joins the next dialogue even when its question has the same number` |

## Что осталось

- Отдельной таблицы ходов нет и alembic в проекте нет: схема — `_DDL` в
  `jobs/pg_schema.py`, применяется на старте под advisory-локом (`IF NOT EXISTS`).
  Уникальность активного хода — там же (`jobs_one_active_turn`); если база уже
  содержит два незавершённых хода одного диалога, индекс не создастся и бэкенд
  честно откажется стартовать — такие строки надо закрыть руками.
- Индикатор «в работе» в списке диалогов (`RecentDialogs`) — нужен `active_turn` в
  `SessionInfo`, сейчас экран узнаёт о ходе, только открыв диалог.
- Старый встроенный поток для хода с диалогом удалён; `POST /ask` (без стрима) для
  сессионного вопроса исполняет ход инлайн, без строки в леджере, и уважает чужой идущий
  ход через `inline_turn`. Убрать буферизованный путь совсем или завести ему строку в
  леджере — отдельная задача: пока ход невидим с другой реплики.

## Известные дефекты (разведка 2026-11-14)

Найдены разведкой по коду; все закрыты, у каждой строки есть тест (у фронтенд-пункта —
`liveAsk.test.tsx` и `SessionScreen.test.tsx`, имена в тексте пункта):

- **pg: один ход на диалог** (было: держится только на process-local lock, две реплики
  API принимали два хода) — частичный уникальный индекс `jobs_one_active_turn` по
  незавершённым `kind=ask` (`subject`, `session_id`) плюс `INSERT ... ON CONFLICT DO
  NOTHING` в `PgJobsLedger.admit`; второй ход получает `TurnRunning` (409) и с другой
  реплики. `test_a_dialogue_takes_one_turn_even_from_two_replicas`,
  `test_two_replicas_admitting_one_dialogue_at_once_let_one_turn_in`.
- **pg: sweeper не закрывал журнал хода** после `reset_interrupted` — `sweep_once` теперь
  зовёт `_close_orphan_turns` на каждом окне, конец пишет `settle_turn` (идемпотентно).
  `test_the_sweep_closes_the_journal_turn_it_gave_up`.
- **`_close_orphan_turns` читал не весь леджер** (`MAX_JOBS=100`) — новый
  `JobLedger.unsettled_turns()` на обоих бэкендах.
  `test_a_turn_owed_an_ending_is_found_below_the_history_cap`.
- **Кросс-нодовый подписчик не видел шагов** — `_replay_until_settled`: журнал читается
  курсором, шаги уходят теми же кадрами, что и живой поток.
  `test_a_turn_on_another_node_replays_the_steps_it_already_took`,
  `test_a_turn_on_another_node_reports_its_steps_while_it_runs` (`test_ask_stream.py`).
- **`admit` без компенсации** — отказ `forget_overflow` после вставки снимает строку и
  отдаёт клиенту исходную ошибку.
  `test_a_turn_that_cannot_be_pruned_after_is_not_left_in_the_queue`.
- **Frontend**: `'stopped'` поверх пришедшего ответа, retry присоединённого хода с
  attach-body, потерянный `firstRefusal` после reload, реплей с дыркой в превью, часы
  глубокого прохода с нуля, немой `role="status"` — всё закрыто коммитами `ca2eb69`,
  `82208c8` (`lib/session.ts::stoppedTurn`, `LiveTurn.request: null` для joined,
  `refusalFold`, `_trim` с головы, `deep.startedAt` от вопроса, стадии в статус-регионе);
  тесты `liveAsk.test.tsx` (a turn joined after a reload, counts the wait from the
  question, a stop) и `SessionScreen.test.tsx` (joins a turn a reload finds still
  unanswered, joins the next dialogue…).
