# Conventions

Обязательны для людей и агентов. Нарушение = PR не мержится.

## 1. Git

### Ветки
- `main` — только через PR, линейная история (squash merge). Merge-коммитов нет.
- Имя: `<type>/<task-id>[-<slug>]` -> `feat/s2-ocr-docling`, `fix/s3-store-filter`, `chore/s1-lock`.
- Одна ветка = один таск из `docs/tasks/`. Один worktree на сессию:
  `git worktree add ../ocrrag-s2 -b feat/s2-ocr-docling`
- Запрещено: force-push в `main`, `--no-verify`, amend чужих коммитов, rebase общей ветки.

### Коммиты
- Conventional Commits, англ, только заголовок, ≤72 симв:
  `type(scope): subject` — `feat(ocr): add docling engine`
- `type`: feat fix docs style refactor perf test build ci chore revert
- `scope` = пакет/порт: `core`, `ocr`, `store`, `pipeline`, `docs`, `ci`
- Атомарность: компилируется + тесты падают не больше, чем падали. WIP-коммиты в ветке допустимы, в `main` — нет.
- `git add` только своих путей. `git add -A` в мультисессионной работе запрещён.

### Агент-сессии (без PR)
- Агент работает в ветке `feat/<task-id>-<slug>` от актуального `main`, коммитит по шагам там.
- В `main` попадает только то, что прошло `make check`; перенос — fast-forward (`git merge --ff-only`), без merge-коммита. PR не нужен, пока сессия одна.
- Незакоммиченный `uv.lock` в ветке — норм; отдельный коммит `chore(deps):`, не в фичевом.
- Ветка живёт до DoD таска; после merge удаляется (`git branch -d`).
- Если шаг не удался — ветка не мержится, коммиты остаются в ней. `main` всегда зелёный.

### Границы владения (конфликтов ноль)
| Артефакт | Владелец | Правило |
|---|---|---|
| `packages/core/**`, `docs/contracts/**` | S1 | чужие сессии не правят; изменения через `docs/tasks/contract-*.md` + ADR |
| `packages/plugin-<name>/**` | автор плагина | никто другой не правит |
| `uv.lock`, корневой `pyproject.toml` | S1 | регенерация только S1; остальные не коммитят lock |
| `alembic/versions/*` | автор миграции | имя `<task-id>_<slug>`, `down_revision` = текущий head |
| `docs/tasks/README.md`, `docs/OPEN_TASKS.md` | — | генерируются `make docs-index`, руками не правим |
| `docs/adr/**` | — | append-only |

### PR
- ≤15 файлов и ≤400 изменённых строк. Плагин-PR: ≤6 файлов (`ports`-impl, `pyproject`, settings, тест, fixture, README).
- Больше — резать на таски.
- Ревью контрактов и `core`: CODEOWNERS обязателен (для агентов — человек либо S1-сессия).
- Тег `v0.1.0` — при первом зелёном walking skeleton.

## 2. Тесты

### Пирамида (все уровни обязательны)
| Уровень | Где | Что проверяет | Скорость |
|---|---|---|---|
| conformance | `packages/core/src/ocrrag_core/conformance/` | каждый плагин соблюдает контракт порта | <5 s |
| unit | `packages/*/tests/` | чистая логика, без I/O | <2 min весь набор |
| integration | `@pytest.mark.integration` | реальные sqlite-vec/pgvector/OCR-движок | минуты |
| e2e | `tests/e2e/` | walking skeleton: pdf -> ответ с цитатой | минуты |
| eval | `packages/eval` | recall@k, MRR, citation precision на golden-set | минуты |

### Обязательные правила
- **Каждый плагин проходит conformance-сьют своего порта.** Без этого плагин не мержится. Сьют живёт в `core`, не в плагине.
- Каждая ветка пайплайна (с/без `reranker`, `hybrid`/`dense`) покрыта тестом.
- Каждый типизированный класс ошибки -> тест, который его поднимает.
- Идемпотентность проверяется явно: два `ingest` одного документа = одинаковое состояние store.
- `make test` = unit + conformance, без сети и без docker. `make test-all` = + integration + e2e.

### Запрещено
- сеть в unit-тестах (включая реальные LLM/облачный OCR) -> только фейки и записанные fixtures;
- `sleep`/polling для синхронизации -> `anyio` events/futures;
- зависимость от порядка тестов, общий мутабельный state между тестами;
- авторетраи флаки-тестов (чинить причину);
- тесты, проверяющие реализацию вместо контракта (`assert obj._cache == {}`);
- снапшоты как единственная проверка логики;
- тесты на настоящем корпусе без фикстуры <1 MB в `packages/*/tests/data/`.

### Данные и детерминизм
- fixtures: `packages/*/tests/data/`, файлы <1 MB, имена по содержимому (`invoice_ru_2p.pdf`).
- фиксированные `seed`, `dpi`, `temperature=0`, сортировка результатов перед сравнением.
- golden-set: `data/golden/*.jsonl`, версионируется, изменение = отдельный PR + запись в eval-отчёт.

### Пороги
- Покрытие меряем не %, а «каждый метод каждого порта покрыт conformance-проверкой» + критические ветки пайплайна.
- Бенч — измерение, а не гейт: тайминги на общем раннере шумят, поэтому цифры сравниваем
  руками, а не переносим в настройки без проверки.
- Метрики качества: падение recall@10 или citation precision >2 п.п. -> красный CI.

## 3. Код

- Python 3.11+, `ruff` (line 100, select `E,F,I,UP,B,ANN,RUF,ASYNC,PT`), `ruff format`.
- `pyright` в strict на `packages/core`; на плагинах — basic.
- Порты — `typing.Protocol` + `@runtime_checkable`. **Никаких ABC и базовых классов.**
- Данные — pydantic-модели с `extra="forbid"`, `frozen=True`. `dict` только для плоских `str:str` атрибутов.
- Свои типы на границах портов: `bytes`/`tuple[float,...]`, не `PIL.Image`/`np.ndarray`/`torch.Tensor`.
- Async везде. Sync-библиотеки оборачивает сам плагин (`anyio.to_thread`).
- Ошибки — типизированные, из `ocrrag_core.errors`. `except Exception` запрещён, кроме границы задачи с логированием и re-raise.
- Никаких `print` -> `logging` (structured, `extra={"trace_id": ...}`), спаны OTel на каждой стадии.
- Никаких глобалов/модульных синглтонов/`os.environ` внутри плагинов: конфиг приходит через `setup()`.
- Адаптер (`apps/*`) импортирует из `services` только публичный фасад подсистемы
  (`ocrrag_services`, `ocrrag_services.jobs`, `ocrrag_services.keys`) и DTO; внутренности
  подсистем — не его API (`ARCH037`, ADR-0076). В `apps/*` нет SQL, файловых журналов и
  lease-логики; выбор бэкенда — конфигурацией (`OCRAG_*_BACKEND`), не кодом в адаптере.
- `TODO`/`FIXME` без `docs/tasks/<id>.md` — красный CI.
- Мёртвый код не коммитим; «на будущее» абстракции без второй реализации — нет.

## 4. Зависимости

- Ядро (`ocrrag-core`) — только `pydantic`, `pyyaml`, `anyio`. Любая новая рантайм-зависимость ядра = ADR.
- Тяжёлые библиотеки (`torch`, `docling`, `paddleocr`) — только в пакете-плагине, не в ядре.
- Пиннить `>=x.y,<x+1`. Lock — `uv.lock`, мерж только S1.
- Проверка гигиены импортов: тест «`import ocrrag_core` не тянет `torch/litestar/typer/rich`».

## 5. Документация

- Контракт = код (`ports.py`, pydantic-модели) + fixture + conformance. Проза в `docs/contracts/*.md` только поясняет, источник истины — код.
- Каждый таск: `docs/tasks/<id>.md` с frontmatter:
  ```yaml
  id: s2-ocr-docling
  owner: session-2
  scope: [packages/plugin-ocr-docling/**, configs/ocr/**]
  depends_on: [s1-core]
  status: planned | doing | review | done
  dod: [conformance-ocr, e2e-sample, bench]
  ```
- Решения — `docs/adr/NNNN-slug.md`: контекст, решение, альтернативы, последствия. Append-only.
- Изменение контракта: аддитивное поле с дефолтом (старые данные читаются как раньше) вносится прямо, с тестом и строкой в описании PR. Ломающее изменение — `docs/tasks/contract-<port>-<change>.md` -> версия `port@N+1` -> ADR.
- Правила интерфейса — `docs/DESIGN.md`, машинная часть — `make design`
  (`scripts/design_check.py`, входит в `make ui-check`). Отклонение от них — ADR, а не
  вкус в ревью.
- `AGENTS.md` тонкий: правила + карта репо, без содержательных деталей.
- Ревью угроз и модель безопасности: PR, добавляющий публичный путь, scope, плагин или колонку с секретом, обновляет `docs/SECURITY.md` (модель угроз §1, контроли §6 правило 9, реестр F-xx) и добавляет негативный тест в `tests/security/` (гейт `docs-check` проверяет ссылку на таску у каждой строки реестра).

## 6. CI (гейты PR)

1. `ruff check` + `ruff format --check`
2. `pyright` (core strict, packages и `scripts` basic)
3. `pytest -q` (unit + conformance)
4. conformance-матрица: все плагины × свой порт
5. `make size` — справочный отчёт о размерах файлов, не блокирует PR (снят 27.11.2026: лимит толкал к дроблению кода ради счётчика строк)
6. `make test-integration` (postgres+pgvector как service; live-тесты без endpoint скипаются сами)
7. `make docs-check` (contracts ссылаются на существующие порты/fixtures, индекс тасок актуален, ADR-номера уникальны, ссылки на ADR живые, inline-ссылки выбранных страниц навигации доступны локально, указатели ADR и экспериментов полны, нет TODO без таска)
8. `make arch` + `make arch-scope` (все ARCH-коды: направления слоёв, таблица портов,
   упаковка плагинов, мёртвые поля конфига; изменённые файлы внутри scope активной таски)
9. `make e2e` (walking skeleton, герметичный: fake-плагины, без OCR/БД)
10. `make eval` с порогами
11. `security` (`.github/workflows/security.yml`): pip-audit, npm audit, bandit,
    semgrep, trivy fs+image, gitleaks; гейт — ноль HIGH/CRITICAL. Waiver — только
    запись в таске с датой и сроком + строка `# waiver: <task-id>` в месте
    подавления; подавление без срока становится постоянным.

Локально перед PR: `make check` (= 1-5 + 7 + 8; integration, e2e и eval — отдельные джобы).
`make bench` — не гейт: запускает `-m bench`, если бенч-тесты есть.

## 7. Агент-сессии

- Перед стартом: прочитать `AGENTS.md`, `docs/CONVENTIONS.md`, свой `docs/tasks/<id>.md`, контракты затронутых портов.
- Работать только в своём worktree и только в `scope` таска. Чужой пакет — не трогать; нужен его рефакторинг -> новый таск.
- Лимит выработки: плагин ≤6 файлов, ядро-срез ≤15 файлов. Больше — остановиться и согласовать.
- DoD таска закрыт только при: зелёный `make check`, conformance пройден, метрика/бенч приложены, `docs-check` зелёный.
- Обнаружил нехватку контракта — не «дописать по месту», а `contract-*.md` и ждать S1.
- Не выдумывать API: если в порте нет метода, его нет.
- Никаких новых зависимостей и миграций без ADR/таска.
- Ревью угроз: если сессия добавляет публичный путь, scope, плагин или секрет — обновить `docs/SECURITY.md` и добавить негативный тест в `tests/security/` (fail-closed по умолчанию, `docs/SECURITY.md` §6).
