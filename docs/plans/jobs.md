# План: очередь заданий — два домена на одном леджере

- Статус: done — j1, j2, j3, j4 сделаны (`docs/tasks/j1-job-domains.md`, `j2-queue-is-ingest.md`, `j4-journal-v6.md`); j5 закрыт частично (`j5-hygiene.md`: логи и доки, payload-вариант `Job` вынесен в отдельный таск) (дата 2026-11-15)
- Основание: разбор очереди заданий после ADR-0117 (ход диалога стал задачей)
- Решает: ADR-0120 «два домена на одном леджере», ADR-0121 «очередь отвечает за ингест», ADR-0122 «домен — колонка таблицы, вид задания — поле документа» (j4)
- Опирается на: ADR-0018 (jobs как in-process механизм), ADR-0033 (durable ingest), ADR-0037 (журнал единиц), ADR-0073 (единый Postgres), ADR-0092 (файл = единица), ADR-0117 (ход = задача), ADR-0119 (правки ревью)
- Не меняет: lease/claim/fencing/дельты прогресса, HTTP чата (`/v1/ask/*`), пайплайн и порты `core`

## 0. Зачем

Ход диалога и ингест документа живут в одной очереди и в одном типе `Job`. Обе работы
durable и обе должны быть durable, но у них разные владельцы, разные бюджеты, разные
скоупы, разное наблюдение и разные экраны. Пока это один список, каждая поверхность
обязана помнить, что в нём два домена, и забывает (см. §1).

Цель плана: **общий проверенный механизм** (леджер, lease, восстановление, дельты)
остаётся один, а **обещания** (кто видит, сколько можно, кто исполняет, кто наблюдает)
становятся по домену. Не «переписать очередь», а провести границу там, где она нужна,
и сделать её проверяемой типами, SQL и тестами.

## 1. Что плохо сейчас

| # | Дефект | Где | Следствие |
|---|---|---|---|
| D1 | `/v1/jobs` отдаёт все `kind`, включая `ask` | `apps/api/src/ocrrag_api/routes/jobs.py:57`, `services/.../jobs/registry.py:331` | в очереди загрузки видны вопросы пользователя |
| D2 | `targets` у хода = текст вопроса | `services/.../jobs/model.py:285` | вопрос печатается там, где ждут имя файла |
| D3 | Web-типы знают `ask`, а метки — нет | `apps/web/src/lib/format.ts:502,530` | `tsc` падает `TS2366` ×2, строка рисуется пустой |
| D4 | `/v1/jobs/{id}/cancel` требует `ingest`, но работает и на `ask` | `services/.../jobs/registry.py:230` | держатель `ingest` останавливает чужой ответ |
| D5 | `/v1/jobs/{id}/retry`, `/units/*` применимы к `ask` | `registry.py:279,287`, `routes/job_units.py` | операции над файлами на задаче без файлов |
| D6 | Окно `MAX_JOBS=100` общее, `forget_overflow` партиционирует по `subject` | `model.py:21`, `pg.py:276` | сто вопросов вытесняют историю ингеста |
| D7 | Бюджет «рейсов» считается по всем строкам | `registry.py:206`, `pg.py:260` | `MAX_PENDING_TURNS`/`MAX_PENDING_JOBS` не разделены: ходы съедают ингест-бюджет |
| D8 | SSE очереди шлёт snapshot со всеми kind | `routes/jobs.py:191` | чат-ходы ездят в трафике очереди |
| D9 | `kind` — вычисляемый каскад if, `Job` — один dataclass на два payload | `model.py:64,267` | новый вид работы = ещё одна ветка в пяти местах |
| D10 | Нет ни одного теста «домены не текут» | `services/tests/test_jobs_*.py` | D1–D8 никто не поймает |

## 2. Целевая картина

**Один леджер, два домена.**

- `JobDomain` = `ingest` | `turn`. Домен — свойство работы, а не её вида: `reread`,
  `batch`, `corpus`, `paths`, `sources`, `upload` — всё `ingest`; `ask` — `turn`.
- Строка в БД/журнале несёт домен и вид явно (колонка `domain`, `kind`), а не выведенные
  читателем из payload. Читатель выводит их только у документа старше v6, и там же
  сверяет объявленное с payload (`ValueError` при расхождении). Колонка в таблице —
  генерируемая из payload: писатель не может оставить её пустой и не может ей соврать
  (ADR-0122).
- Разделяются **обещания**, а не механизм:

| Обещание | ingest | turn |
|---|---|---|
| список | `GET /v1/jobs` | журнал диалога + `/v1/ask/stream` (attach) |
| адресация по job id | `GET /v1/jobs/{id}`, `cancel`, `retry`, `units/*` | нет публичного job id |
| скоуп остановки | `ingest` | `ask` |
| окно истории | `MAX_INGEST_JOBS` | `MAX_TURN_JOBS` |
| очередь приёма | `MAX_PENDING_INGEST` | `MAX_PENDING_TURNS` |
| исполнение | воркер без `chat` | только воркер с `chat` (лейн `turn`) |
| наблюдение | `/v1/jobs/stream` (SSE) | `/v1/ask/stream` (кадры хода) |

- `targets` остаётся **файловым** полем ингеста. У хода — `turn.query`; в DTO ингеста
  текста вопроса нет вообще, поэтому утечь ему некуда.
- Общий код остаётся общим: `JobLedger` (протокол), `FileLedger`, `PgJobsLedger`,
  `reset_interrupted`, `journal_delta`, `claim_loop`/`sweep_loop`, `JobUnit`.

**Почему одна таблица, а не две.** Две таблицы = два claim-loop, два восстановления,
два набора миграций и два способа потерять fencing. Колонка `domain` + частичные индексы
дают ту же изоляцию запросов при одном механизме. Альтернатива (две таблицы) отвергнута
в ADR-0120.

## 3. Инварианты (что должно стать правдой, и чем проверяется)

| # | Инвариант | Тест |
|---|---|---|
| I1 | `GET /v1/jobs` не содержит ни одной строки домена `turn` | `apps/api/tests/test_jobs_domain_routes.py` |
| I2 | job id хода не адресуется ingest-маршрутами: `GET`, `cancel`, `retry`, `units/*` → 404 (не 403) | там же |
| I3 | Остановить ход можно только скоупом `ask`, и только свой | `services/tests/test_jobs_domains.py`, `tests/security/` |
| I4 | Окно `MAX_INGEST_JOBS` считается только по `ingest`; 200 закрытых ходов не вытесняют ни одного ингест-задания | `test_jobs_domains.py` (оба леджера) |
| I5 | `MAX_PENDING_INGEST` и `MAX_PENDING_TURNS` не вычитаются друг из друга | `test_jobs_lanes.py` |
| I6 | Воркер без `chat` не клеймит `turn`; воркер ингеста не клеймит `turn` | `test_jobs_lanes.py` |
| I7 | `GET /v1/jobs/stream` не шлёт `turn` ни в snapshot, ни событием | `apps/api/tests/test_jobs_stream.py` |
| I8 | Web-тип `IngestKind` не содержит `ask`; `tsc --noEmit` зелёный | `make ui-check`, `apps/web/src/lib/jobs.test.ts` |
| I9 | `Job.targets` у хода пуст; текст вопроса живёт в `job.turn.query` | `test_jobs_turns.py` |
| I10 | Колонка `domain`/`kind` совпадает с выводом из payload на каждом прочитанном документе | `test_jobs_journal.py`, `test_jobs_pg.py` |
| I11 | `unsettled_turns` по-прежнему не ограничен окном истории | `test_jobs_recovery.py` (существующий) |
| I12 | Оба леджера проходят один сьют доменов (`jobs_conformance.py`) | `test_jobs_domains.py` |

## 4. Таски

Правила: один таск = одна ветка = один PR ≤15 файлов ≤400 строк; `make check` зелёный
на каждом шаге; каждый таск закрывается `docs/tasks/<id>.md` + обновлением
`docs/tasks/README.md` (`make docs-index`).

### j1-job-domains — домен в services (без изменения провода)

Поведение API не меняется, но леджер и реестр учатся отвечать «по домену».

- `jobs/model.py`: `JobDomain` (StrEnum), `IngestKind` (StrEnum: `upload`, `sources`,
  `paths`, `corpus`, `reread`, `batch`), `JobKind = IngestKind | ask`; `Job.domain`
  (свойство), `Job.kind` больше не единственная точка правды; `Job.targets` для хода — `()`.
- `jobs/store.py` (протокол + `FileLedger`): `list_for(subject, limit, *, domain)`,
  `pending_count(local_pending, *, domain)`, `forget_overflow(max_jobs, *, domain, subject=None)`.
- `jobs/pg.py`: те же сигнатуры; SQL получает `WHERE domain = %s`; `forget_overflow` —
  `PARTITION BY subject` внутри домена.
- `jobs/registry.py`: `list(principal, *, domain=JobDomain.ingest)`, `_prune` зовёт
  `forget_overflow` дважды, `_admit` считает бюджет своего домена.
- `jobs/__init__.py`: экспорт `JobDomain`, `IngestKind`.
- DoD: существующие тесты зелёные без правки ожиданий, кроме сигнатур; новый
  `services/tests/test_jobs_domains.py` (I3, I4, I5, I12).
- Риск: `registry.py` 498 строк — лимит `make size`; вынести `_admit`/`_prune` в
  `jobs/admission.py`, если файл перевалит 500.

### j2-queue-is-ingest — граница на проводе (лечит симптом)

- `apps/api/.../routes/jobs.py`: `GET /v1/jobs` → `list(principal, domain=ingest)`;
  `GET /v1/jobs/{id}`, `cancel`, `retry` → 404, если `job.domain is turn`;
  SSE snapshot/события — только ingest-домен.
- `apps/api/.../routes/job_units.py`: те же 404 на домен.
- `apps/api/.../job_schemas.py`: `JobStatus.kind: IngestKind` (в DTO очереди `ask`
  невыразим); `JobKind` остаётся в схеме чата, если он там нужен.
- `apps/web/src/api/schema.d.ts` (регенерация), `api/types.ts`: `IngestKind`/`JobKind`.
- `apps/web/src/lib/format.ts`: `jobGoalLabel`/`jobNameLabel` типизируются по `IngestKind`
  → `TS2366` уходит вместе с необходимостью ветки `ask`; `apps/web/src/lib/jobs.ts`,
  `lib/jobUnits.ts` — то же.
- `docs/API.md`: `/v1/jobs` — «только ингест», добавлен `?kind=` (значения `IngestKind`,
  неизвестное — 400), `/v1/jobs/{id}` — «404 для задачи диалога».
- `docs/SECURITY.md`: строка F-30 — `cancel` по job id обходил скоуп `ask` (D4), закрыт;
  негативный тест в `tests/security/`.
- DoD: I1, I2, I7, I8; e2e-проверка «чат не появляется в очереди» (Playwright).
- Это единственный таск, который виден пользователю: после него вопросы из очереди
  исчезают.

### j3-lanes — закрыто раньше плана

Лейны уже есть с ADR-0119 §5: `claim_next(..., turns=…)` и вторая полоса в `claim_loop`,
нода без `chat` ходов не клеймит (`services/tests/test_jobs_lanes.py`). Из плана осталось
только то, что сделано в j1: бюджет приёма считается по домену. Отдельного таска нет.
Остаток на будущее — назвать лейн доменом (`turns: bool` → `domain: JobDomain`), когда
появится третий домен; сейчас это переименование без поведения.

### j4-journal-v6 — вид задания на диске

Сделано: `docs/tasks/j4-journal-v6.md`. Решает ADR-0122.

- `jobs/journal.py`: `JOURNAL_VERSION = 6`; в документ пишутся `domain` и `kind`;
  v5 читается (домен выводится, как сегодня), v6 старшим воркером отвергается.
- `jobs/pg_schema.py`: миграция аддитивная и идемпотентная:

  ```sql
  ALTER TABLE jobs ADD COLUMN IF NOT EXISTS domain text;
  ALTER TABLE jobs ADD COLUMN IF NOT EXISTS kind text;
  UPDATE jobs SET
    domain = CASE WHEN payload->>'turn' IS NOT NULL THEN 'turn' ELSE 'ingest' END,
    kind   = COALESCE(kind, payload->>'kind')
  WHERE domain IS NULL;
  ALTER TABLE jobs ALTER COLUMN domain SET NOT NULL;
  CREATE INDEX IF NOT EXISTS jobs_domain_state_created
    ON jobs (domain, state, created_at, id);
  ```

  Backfill — один раз под тем же `ocrrag:schema` advisory lock, что и `CREATE TABLE`.
- `jobs/store.py` (`FileLedger`), `jobs/pg.py`: чтение по колонке, проверка сходимости
  (I10) — `ValueError`, а не молчаливый перекос домена.
- DoD: I10, I11; тест «старый документ (v5) читается, новый отвергается старым»;
  `test_jobs_pg.py` — миграция на живой таблице.
- Как сделано: `domain`/`kind` в `jobs` — генерируемые колонки (колонка, заполняемая
  писателем, ломала бы вставки реплики со старым кодом — ADR-0122 §3), а схема
  применяется один раз: перед DDL идёт чтение каталога, поэтому старт рядом с пишущей
  репликой больше не берёт `ACCESS EXCLUSIVE` (это ловило дедлок на двух репликах).
- Фикстуры-файлы не понадобились: v5-документ собирается из `_dump` минус два поля, а
  строка «как от старой реплики» пишется прямо в живую таблицу.

### j5-hygiene — модель и наблюдаемость

Сделано частично: `docs/tasks/j5-hygiene.md` — лог `job submitted domain=… kind=… id=…`,
`docs/ARCHITECTURE.md` и `docs/multi-node.md` называют домен колонкой. Payload-вариант
`Job` (сумма типов вместо набора optional-полей) вынесен в отдельный будущий таск: он
ничего не чинит, а меняет половину `services/tests/jobs_*`.

- `jobs/model.py`: `Job` получает один payload-вариант (`ingest` | `turn`) вместо набора
  optional-полей; `kind` — поле, а не каскад if.
- Логи: `log.info("job submitted", extra={"domain", "kind", "job_id"})`; метрики
  (если появятся) — `jobs_pending{domain}`.
- `docs/ARCHITECTURE.md`: строка про домены; `docs/multi-node.md`: лейны и `--lanes`.
- DoD: `make check` + `make arch` + `make size`; `scripts/size_baseline.json` обновлён,
  если появились новые файлы.
- Не обязателен для закрытия симптома: это долг, который можно отложить (см. §7).

## 5. Что меняется на проводе

| Маршрут | Было | Стало |
|---|---|---|
| `GET /v1/jobs` | все задачи | только `ingest`; `?kind=upload\|sources\|paths\|corpus\|reread\|batch` |
| `GET /v1/jobs/{id}` | любая | 404, если домен `turn` |
| `POST /v1/jobs/{id}/cancel` | `ingest`, любая задача | `ingest` + только `ingest`; ход — `POST /v1/ask/stop` |
| `POST /v1/jobs/{id}/retry`, `DELETE/PATCH/POST /units/*` | любая | 404 на домене `turn` |
| `GET /v1/jobs/stream` | все | только `ingest` |
| `kind` в `JobStatus` | 7 значений | 6 (без `ask`) |

Чат не меняется: `POST /v1/ask/stream`, `GET /v1/ask/stream?session=`, `POST /v1/ask/stop`
уже покрывают наблюдение и остановку хода (ADR-0117).

## 6. Что меняется в web

- `JobStatus.kind: IngestKind` → ветки `ask` в `format.ts`/`jobs.ts` становятся
  недостижимыми, компилятор это проверяет (сейчас — две ошибки `TS2366`).
- `QueueScreen`/`JobList`/`JobRow`/`JobFiles` не получают ни одной строки домена `turn`:
  фильтр на сервере, а не в браузере.
- `useDismissedJobs` продолжает работать по id ингест-заданий; «Очистить завершённые»
  больше не прячет чат-ходы (их там нет).
- `AppLayout` (полоска прогресса) считается по ingest-списку — после j2 автоматически.
- Метка вида (`jobKindNote`) сохраняется только для ингеста; `ask` в очереди не
  появляется, поэтому переводить её не нужно.

## 7. Порядок, остановки, откат

1. j1 (services, поведение видимое не меняется) → `make check` зелёный.
2. j2 (симптом исчезает) — **стоп-точка**: проверить руками очередь и чат, снять
   `?job=`-ссылку на ход (теперь 404 — экран должен сказать «задание не найдено», не
   падать).
3. j3 (лейны) — стоп-точка: multi-node стенд, `compose.multi.yaml`.
4. j4 (формат) — самая рискованная фаза: миграция БД + чтение старых журналов.
   Пройдено на живой таблице: 20 pg-тестов, холодный старт трёх реплик в новую базу.
5. j5 — можно отложить; он не нужен, чтобы очередь перестала показывать вопросы.

Откат: j1/j2/j3 — обычный revert (схема не менялась). j4 — колонки аддитивные,
старый код их игнорирует; откат кода не требует отката схемы. Журнал v6 — вперёд:
воркер, откаченный на v5, пропустит документы v6 (по правилу «неизвестная версия —
skip»), поэтому j4 выкатывается после того, как все ноды обновлены.

## 8. Не входит в план

- Новый брокер/очередь (Redis, Celery, NATS): durable леджер уже даёт то, что нужно.
- Разделение на две таблицы: отвергнуто (ADR-0120).
- Вынос jobs в порт `core`: очередь — прикладной механизм `services`, `core` про неё не
  знает и не должен.
- Изменение lease/claim/fencing/дельт: поведение проверено ревью (ADR-0119).
- История ходов в очереди как отдельный экран: наблюдение хода — чат.
