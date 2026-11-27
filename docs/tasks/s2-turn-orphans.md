---
id: s2-turn-orphans
owner: session-2
scope:
  - services/src/ocrrag_services/jobs/cluster.py
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/pg_sql.py
  - services/src/ocrrag_services/jobs/store.py
  - services/src/ocrrag_services/jobs/turns.py
  - services/tests/jobs_conformance.py
  - services/tests/test_jobs_pg.py
  - services/tests/test_jobs_turns.py
  - docs/tasks/s2-turn-orphans.md
depends_on: [s2-queued-turns]
status: done
dod:
  - sweep-closes-a-gave-up-turn
  - an-orphan-turn-is-found-below-the-history-cap
---

# s2-turn-orphans: ход, который никто не закрыл

## Зачем

Два дефекта `s2-queued-turns`, найденные разведкой 2026-11-14 и не исправленные тогда:
оба про один и тот же вопрос «кто дописывает окончание хода, которого уже нет».

1. **pg: sweeper не закрывает журнал хода** (`cluster.py`). `sweep_loop` отдаёт оборванный
   ход через `reset_interrupted` (`failed`, без переигровки), но окончание в журнал не
   пишет никто: фолловер получает `TurnEnded("Interrupted")` из леджера, а перечитанный
   диалог — вопрос без ответа, до рестарта процесса с `chat=`.
2. **`_close_orphan_turns` читает не весь леджер** (`turns.py`, `MAX_JOBS=100`): если в
   леджере больше ста более новых работ, ход с невыплаченным окончанием не закроется
   никогда. Старый вопрос — ровно тот, который ждёт ответа, поэтому «окно истории» —
   неправильный вопрос к леджеру.

## Решение

- **Ответственность за окончание — у того, кто отдаёт ход.** `sweep_loop` после каждого
  окна (не только когда что-то отдал этот узел) зовёт `_close_orphan_turns`; проход
  идемпотентен (`settle_turn` — единственный судья «один конец на ход») и на реплике без
  `ChatService` возвращается сразу. Так закрывает тот, у кого журнал есть, а не тот, кто
  первым увидел смерть лиза. Один шаг вынесен в `sweep_once` — его и проверяют тесты.
- **Список ходов берётся у леджера, а не из окна истории.** Новый метод протокола
  `JobLedger.unsettled_turns()`: файловый бэкенд фильтрует предикатом `unsettled_turn`,
  pg — тем же предикатом в SQL (`state in terminal`, `turn_question_seq > 0`,
  `turn_closed` не `true`, `ORDER BY created_at, id`). `MAX_JOBS` остаётся размером
  витрины истории, а не границей правды.
- **Поведение файлового режима не меняется**: он по-прежнему обходит свой рабочий набор
  (`_jobs`), потому что там один процесс и словарь и есть очередь.

## DoD

| Проверка | Где |
| --- | --- |
| `sweep-closes-a-gave-up-turn` | `test_the_sweep_closes_the_journal_turn_it_gave_up`, `test_jobs_pg.py: test_the_sweeper_leaves_a_gave_up_turn_for_the_journal` |
| `an-orphan-turn-is-found-below-the-history-cap` | `test_a_turn_owed_an_ending_is_found_below_the_history_cap`, `test_a_restore_closes_an_old_orphan_in_a_deep_file_ledger`, `test_jobs_pg.py: test_an_orphan_turn_is_found_under_a_hundred_newer_jobs`, `jobs_conformance.py` (оба бэкенда) |

pg-путь без DSN скипается штатно (`pg_available`), как и весь `test_jobs_pg.py`.

## Что осталось

- Два закрывающих прохода на двух репликах могут одновременно решить, что ход не закрыт:
  запись в журнал идемпотентна (второй конец на тот же ход не появляется), а флаг
  `turn_closed` в леджере пишется без блокировки, поэтому в узком окне две реплики обе
  считают ход незакрытым и обе пишут конец. Лишняя запись отсекается `settle_turn`, но
  работа делается дважды; лечится атомарным claim'ом (`UPDATE ... WHERE turn_closed IS NOT
  TRUE`) — отдельной задачей, вместе с таблицей ходов.
- Остальные дефекты из `s2-queued-turns` (лок-на-диалог в pg, кросс-нодовый реплей шагов,
  компенсация `admit`, фронтенд) закрыты позже и в другой карточке: `0464b49` (индекс),
  `063db90`/`9710a07` (реплей и наблюдение через журнал), `0464b49` (компенсация),
  `ca2eb69` (экран). В этой карточке остаётся только атомарный claim `turn_closed`.
