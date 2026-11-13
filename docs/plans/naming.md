# План: идеальный нейминг `ocrrag` — один словарь на все слои

- Статус: предложение (план + черновик словаря). Ни одна фаза не начата
- Основание: ревизия имён на `97bb233` (пакеты, ядро, `services`, `apps/*`, `labs`,
  `docs/adr`)
- Решает: ADR-0088 «имя — это контракт: словарь, слои, суффиксы» (единственный ADR плана;
  `0068-ci-step.diff` и дырки `0079–0082` чинятся отдельно, см. N6)
- Опирается на: ADR-0056 (механизм, не политика), ADR-0065 (правило живёт на сервере),
  ADR-0070 (схема — контракт), ADR-0071 (версия пути), ADR-0076 (состояние в `services`),
  ADR-0077 (словарь провода генерируется)
- Не меняет: JSON-поля, HTTP-пути, entry points `ocrrag.<port>`, имена таблиц и ролей
  Postgres, формат журналов, поведение пайплайна

## Зачем

Нейминг в проекте уже архитектурный: пакеты, порты и ошибки названы по роли, и это
закреплено гейтами (`ARCH012`, `ARCH025`, `ARCH029`). Слабое место — **словарь**: одно
понятие носит три имени, три понятия носят одно. Замеры на `97bb233`:

| Что | Факт |
|---|---|
| Написания имени проекта | `ocrrag` (3105), `OCRAG` (412), `OcrRag` (49), `OCRRAG` (43) |
| Префикс env | `OCRAG_*` — 87 файлов, `OCRRAG_*` — 16 файлов (labs, 3 live-теста, `labs/sft_rig.py`) |
| `chunk` / `hit` / `fragment` / `passage` / `window` в коде | 427 / 186 / 16 / 11 / 115 |
| `Document*` классов на 4 смысла | `Document`, `DocumentStat`, `DocumentInfo`, `DocumentPage`, `DocumentPages` |
| Одно имя в двух слоях | `DocumentChunks` — `types.py:291` и `views.py:401`, схемы разные |
| Суффиксы wire-моделей | `*View` (8), `*Info` (7), `*Report` (6), `*Stat` (1) — без правила |
| Веб-компоненты вне `PascalCase` | `attach.tsx`, `blocks.tsx`, `panel.tsx`, `button.ts`, `select.tsx`, `panelPlace.ts` |
| `Marker.tsx` | экспортирует `Text`; `ui.tsx` — 12 компонентов в одном файле |
| Глоссарий терминов | отсутствует (`docs/` не содержит ни `glossary`, ни «словарь терминов») |

Цена не косметическая: `DocumentPage` ≠ `DocumentPages` — разница в одну букву при разном
смысле; два `DocumentChunks` — это будущий баг на границе слоёв; «источник» в UI означает и
цитату, и запись коннектора; `--show-hits` в CLI подписан словом `fragments` в собственном
докстринге. Плюс два префикса окружения — это грабли для того, кто настраивает деплой.

Цель плана — **не «переименовать всё красиво»**, а сделать так, чтобы:
1. у каждого понятия было одно слово, и оно лежало в `docs/GLOSSARY.md`;
2. имя однозначно говорило слой и роль (суффикс = слой, корень = предметная область);
3. правило было проверяемым — иначе оно умрёт через месяц.

## 0. Принципы

1. **Одно понятие — одно слово, во всех слоях.** Термин, которого нет в глоссарии, — не
   термин. Синоним в идентификаторе — ошибка, а не вкус.
2. **Имя говорит слой.** `*View` — проекция на провод (`services`); `*Request`/`*Response` —
   тело HTTP; `*Stat` — агрегат хранилища; `*Result` — то, что вернул use case;
   `*Options` — конфиг стадии; `*Settings` — конфиг плагина. Один суффикс — один слой.
3. **Имя говорит роль, а не реализацию.** Уже соблюдается (`OcrEngine`, `Chunker`,
   `Reranker`); новое имя проверяется этим же правилом.
4. **Отображаемое слово живёт в адаптере.** Русский текст — `apps/*` и `lib` веба
   (`ARCH033`); в коде — английский термин из глоссария.
5. **На проводе имя — контракт.** `title`, `source`, `hits`, путь `/v1/documents` и entry
   point `ocrrag.store` не двигаются без версии и срока. Переименование **класса** —
   не переименование **JSON**: `schema.d.ts` генерируется, а `apps/web/src/api/types.ts`
   уже алиас-слой, поэтому имя компонента OpenAPI меняется в одном файле веба плюс
   в переводе `types.ts`.
6. **Идентичность не двигается бесплатно.** ADR-имена, страницы `docs/contracts/ports@N.md`,
   `labs/` — истории не переписываем: они описывают прошлое, а не текущее правило.
7. **Правило без гейта — пожелание.** Каждая фаза закрывается проверкой `make naming`
   (`NM01…NM07`), а не обещанием в ревью.

## 1. Целевая схема

### 1.1 Слои и суффиксы

| Слой | Где | Форма | Пример | Сейчас |
|---|---|---|---|---|
| Порт | `core/ports.py` | роль, `Protocol` | `OcrEngine`, `Store` | ✅ |
| База данных ядра | `core` | `Model` | `Model` (frozen, `extra=forbid`) | ❌ `Spec` |
| Предметные данные ядра | `core/types.py` | без суффикса | `Document`, `Chunk`, `Hit`, `Citation` | ✅ |
| Самоописание пайплайна | `core` | `*Description` | `StageDescription` | ✅ |
| Конфиг стадии | `core` | `*Options` | `ChunkOptions` | ✅ |
| Конфиг плагина | `plugin-*/settings.py` | `*Settings` | `PaddleSettings` | ✅ |
| Агрегат хранилища | `core`/`services` | `*Stat` | `DocumentStat` | ✅ |
| Проекция на провод | `services` | `*View` | `PageView`, `ChunkWindowView` | ⚠️ половина `*Info`/`*Report` |
| Результат use case | `services` | `*Result` | `IngestResult`, `DeleteResult` | ❌ `*Report` |
| Тело HTTP | `apps/api/schemas.py` | `*Request`/`*Response` | `AskRequest`, `AskResponse` | ✅ |
| Ошибка | `core/errors.py` | `*Error`, `...Unavailable`, `...Failed` | `StoreUnavailable` | ✅ (`OcrRagError` — см. N1) |

### 1.2 Глоссарий (черновик; N0 переносит его в `docs/GLOSSARY.md`)

| Термин | Код | В интерфейсе | Определение | Запрещённые синонимы в коде |
|---|---|---|---|---|
| document | `document` | документ | единица индекса: байты + канонический OCR-результат | `doc`, `file` (в идентификаторах) |
| page | `page` | страница | страница документа; `page_from`/`page_to` — включительный интервал | — |
| block | `block` | блок | типизированный кусок страницы (`BlockType`) | `line`, `region` (для `Block`) |
| chunk | `chunk` | фрагмент | единица индексации, то, что хранится и ищется | `fragment`, `passage` (в идентификаторах) |
| hit | `hit` | — (внутреннее) | пара «chunk + score» из поиска | `match`, `result` |
| window | `window` | окно | интервал страниц **или** символьный отрезок chunk'а для показа | «window» для chunk'а |
| snippet | `snippet` | цитата | вырезанный из chunk кусок под конкретное утверждение | `excerpt` |
| citation | `citation` | сноска (номер в ответе) | ссылка ответа на chunk: `document_id` + `chunk_id` + страницы | `source` (для цитаты) |
| source | `source` | источник / файл | URI, откуда байты пришли (`Document.source`); `source_name` — имя файла | «источник» для цитаты |
| connector entry | `SourceInfo`→`SourceView` | файл для индексации | запись, которую коннектор может проиндексировать | `entry`, `item` |
| corpus | `corpus` | корпус | набор документов одного namespace | `collection` (только для тега) |
| namespace | `namespace` | — | физическое пространство имён хранилища (`ns` в подписях порта) | `collection`, `index` |
| store | `store` | хранилище | бэкенд векторов + лексики (`Store`, `LexicalIndex`) | `db`, `backend` (для `Store`) |
| index | `index` | индекс | собранные данные + их отпечаток (`index_hash`) | `store` (для данных) |
| session | `session` | диалог / «Чат» (экран) | журнал ходов; **в коде только `session`** | `dialogue`, `conversation`, `thread` |
| turn | `turn` | ход | один вопрос + ответ внутри сессии | `message` (для всей пары) |
| job | `job` | задача | отложенная работа с lease и журналом | `task` (в коде) |
| key | `key` | ключ доступа | объект доступа со scope, сроком и аудитом | `token` (в коде, кроме JWT-контекста) |
| spec | `spec` | — | YAML-описание пайплайна (`PipelineSpec`, `OCRAG_SPEC`) | `config` (для пайплайна) |
| settings | `settings` | — | конфиг одного плагина | `config`, `options` |
| options | `*Options` | — | значения одной стадии пайплайна | `params`, `args` |

Сокращения — только эти и только в подписях порта и в аргументах «горячих» функций:
`ns` (namespace), `flt` (filter), `opts` (options), `doc`/`chunks` в лямбдах внутри модуля.
В именах классов, полей DTO и публичных функций сокращений нет.

### 1.3 Написание имени проекта

| Где | Форма | Пример |
|---|---|---|
| Пути, пакеты, модули, образы, DSN | `ocrrag` | `ocrrag_core`, `ocrrag/ocrrag` |
| env | `OCRAG_` | `OCRAG_STORE_DSN` |
| CamelCase-класс | `OcrRag` | `OcrRagError` |
| Проза, заголовки | `OCR-RAG` | README |
| Заголовок HTTP | `x-ocrrag-csrf` | уже на проводе — оставить, зафиксировать как канон |

## 2. Что переименуется и куда

### 2.1 Ядро (`packages/core`) — фаза N2, владелец S1

| Сейчас | Станет | Почему | Цена |
|---|---|---|---|
| `Spec` (`types.py:58`, 47 наследников, 25 файлов) | `Model` | `Spec` — ещё и YAML пайплайна (`PipelineSpec`, `OCRAG_SPEC`): коллизия в центре ядра | механическая: `sed` + `pyright` |
| `DocumentChunks` (`types.py:291`) | `ChunkWindow` | это **окно** чанков цитаты, и так его описывает докстринг | 1 класс + conformance-фикстуры |
| `plain.py` | `plain_text.py` | `plain` уже значит «answerer без тулов» (`plugin-answerer-plain`) и «датасет для дистилляции» (`labs/plain_from_deep.py`); здесь это «текст без разметки» | `git mv` + 4 импорта |
| `OcrRagError` | `OcrRagError` (оставить) | единственное CamelCase-написание — канон из §1.3 | — |

### 2.2 `services` — фаза N3, один суффикс на слой

| Сейчас | Станет | Почему |
|---|---|---|
| `IngestReport`, `DeleteReport`, `ReindexReport`, `RereadPageReport`, `ScanReport`, `RegionReport` | `*Result`, `RegionRead` | это результат, никто ничего не «репортит»; `RegionRead` уже так зовётся в вебе (`RegionRead.tsx`) |
| `DocumentInfo` (`views.py:288`) | `DocumentView` | wire-проекция; `*Info` больше не значит ничего |
| `StageInfo`, `SourceInfo`, `PipelineInfo` | `StageView`, `SourceView`, `PipelineView` | то же правило |
| `DocumentPage` (`views.py:366`) | `CorpusPage` | страница **списка** корпуса; снимает коллизию с `DocumentPages` |
| `DocumentPages` (`page_views.py:135`) | `DocumentPages` (оставить) | это действительно страницы документа |
| `DocumentChunk`, `DocumentChunks` (`views.py:381,401`) | `ChunkView`, `ChunkWindowView` | элемент окна и само окно |
| `naming.py` | `display_names.py` | модуль про отображаемые имена, а не про имена в коде |
| `models.py` (`ServiceModel` + 2 DTO) | `service_model.py` | `models` — свалка; правило двух |
| `views.py` (447 строк, 20 классов) | `corpus_views.py` + `ingest_views.py` | один ресурс — один файл, до порога `size_check` |

На проводе меняются **имена компонентов OpenAPI**, не поля. Веб правится в одном месте —
`apps/web/src/api/types.ts` (алиас-слой) — плюс регенерация `schema.d.ts` (`make ui-types`).

### 2.3 `apps/web` — фаза N4

| Сейчас | Станет |
|---|---|
| `attach.tsx` (2 экспорта) | `AttachedDocuments.tsx`, `AttachPanel.tsx` |
| `blocks.tsx` | `TextBlocks.tsx` |
| `Marker.tsx` (+ `export function Text`) | `HighlightedText.tsx` (+ `HighlightedText`) |
| `panel.tsx` (3 экспорта) | `PanelHead.tsx`, `SearchField.tsx`, `PanelHints.tsx` |
| `button.ts` / `ui.tsx` (12 экспортов) | `button.ts` остаётся (нет JSX); `ui.tsx` разбивается по правилу двух |
| `select.tsx` | `Select.tsx` |
| `panelPlace.ts` | `panelPlace.ts` (оставить: не компонент, константа) |

Правило: файл компонента — `PascalCase.tsx` и содержит экспорт с тем же именем; `.ts` — для
модулей без JSX; больше трёх экспортов в одном файле — разбить.

### 2.4 Написание и префикс — фаза N1

| Где | Правка |
|---|---|
| `labs/*.sh`, `labs/*.py` (`searcher_run.sh`, `sft_rig.py`, `lexical_bm25.py`, …) | `OCRRAG_*` → `OCRAG_*`: один префикс, кроме локальных переменных шелла |
| `packages/plugin-{embed,rerank,contextualizer}-*/tests/test_live_*.py` | `OCRRAG_*` → `OCRAG_*` |
| `docs/tasks/labs-mlx-servers.md`, `s1-contextualizer.md`, `s2-plain-sft-dataset.md` | перечисление переменных — на `OCRAG_*` || `apps/api/.../routes/auth.py:19` `CSRF_HEADER = "x-ocrrag-csrf"` | оставить; записать в глоссарий как каноническое написание заголовка |

### 2.5 Что сознательно **не** трогаем

- JSON-поля (`source`, `source_name`, `hits`, `title_source`), пути `/v1/...` и коды ответов.
- Entry points `ocrrag.<port>` и имена пакетов (`ARCH012/025`).
- Таблицы, роли и DSN Postgres (`scripts/db_roles.sql`).
- `docs/contracts/ports@1…@9.md` — исторические страницы: `class DocumentStat(Spec)` там
  остаётся, это снимок контракта на ту версию.
- `docs/adr/**` — append-only, включая `a-citation-is-a-window` и соседство
  существительных с предложениями: это запись решений, не правило.
- `labs/` — переименовываем только env-префикс; `deep_`/`sft_`/`lfm3_`/`fb_`/`rr_`
  остаются (см. N5 — их расшифровывает README, а не `git mv`).
- `Hit`, `Chunk`, `Snippet`, `Citation` — термины уже правильные; меняется только их
  дисциплина в докстрингах.

## 3. Дорожки

### N0. Словарь и правила (1–2 дня, ничего не переименовывается)

1. `docs/GLOSSARY.md`: §1.2 целиком — термин, код, слово интерфейса, определение,
   запрещённые синонимы. Это единственный источник истины по словам.
2. `docs/CONVENTIONS.md` → новый раздел «4. Имена» (нумерация последующих сдвигается):
   §1.1 (суффиксы по слоям), §1.3 (написание), список сокращений, «имя на проводе —
   контракт, имя класса — нет».
3. ADR-0088: контекст (три имени на понятие), решение, альтернативы (оставить как есть;
   переименовать провода), последствия (диффы, правило `types.ts`).
4. Решение по совместимости схем (**§5**, вопрос 4) фиксируется здесь же: по умолчанию
   `title=` для OpenAPI-моделей не вводим — переименование класса становится переименованием
   компонента схемы, и это приемлемо, потому что клиент у схемы один и он наш. Если владелец
   выберет обратное, N0 переписывается до старта N3.

DoD: глоссарий и раздел живут, `make docs-check` зелёный, ни одна строка кода не тронута.

### N1. Одно написание и один префикс (0.5 дня)

§2.4. Гейт `NM01`: в `labs/`, `packages/`, `apps/`, `scripts/`, `docs/` нет `OCRRAG_`
(исключение — строка в `docs/GLOSSARY.md`, где запрет описан). Гейт `NM02`: `OcrRag`
встречается только перед `Error`.

DoD: 0 вхождений `OCRRAG_` вне глоссария; `make check` зелёный; `docs/tasks/*` с
переменными обновлены.

### N2. Ядро: `Spec` → `Model` и окно (3–5 дней, владелец S1)

§2.1. Порядок внутри фазы — от дешёвого к дорогому: `plain.py` (`git mv`, 1 PR), затем
`ChunkWindow` (1 PR), затем `Model` (механический PR, ≤15 файлов по `CONVENTIONS` → режется
на 3–4 таска `nm-core-1…4` с `scope` по каталогам).

Ограничения: `ports.py` не меняется (это контракт), `docs/contracts` не правится,
`PROTOCOL_MAJOR` не двигается — фаза N2 не является изменением контракта.

DoD: `pyright` strict зелёный, conformance зелёный, `make size` не вырос.

### N3. `services`: один суффикс на слой (3–4 дня, один PR на таблицу)

§2.2. Разбивается на три PR: (а) `*Report` → `*Result`; (б) `*Info` → `*View` +
`DocumentPage` → `CorpusPage`; (в) чанки и структурное (`naming.py` → `display_names.py`,
`models.py` → `service_model.py`, разбор `views.py`).

Проверка на каждом шаге: `make ui-types` переписывает `schema.d.ts`, `apps/web/src/api/types.ts`
переводит новые имена в старые алиасы, `make ui-check` зелёный, `git diff` по `openapi.json`
показывает **только** `components.schemas.*` (не поля и не пути) — это и есть доказательство,
что провод не поехал.

DoD: ни одного `*Report`/`*Info` в `services`; `grep -c '"properties"' openapi.json` не
изменился относительно `main`.

### N4. Веб: файл = компонент (1–2 дня)

§2.3. Порядок: `Marker.tsx` → `HighlightedText.tsx` (2 импортёра), `blocks.tsx` →
`TextBlocks.tsx`, `attach.tsx` → два файла, `panel.tsx` → три, `ui.tsx` → по правилу двух,
`select.tsx` → `Select.tsx`.

Гейты `WB09`/`WB10` в `scripts/web_boundary_check.py`: файл в `components/`/`routes/`, чей
экспорт — React-компонент, обязан называться `PascalCase`; имя файла обязано совпадать хотя
бы с одним экспортом.

DoD: `npm run typecheck`, `npm test`, `make web-size` зелёные; ни одного импорта по старому
пути.

### N4b. Русский словарь интерфейса (2–3 дня, можно отложить)

Единственная содержательная правка текста, а не кода: «источник» сейчас означает и цитату
(«Скопировать фрагмент с источником», `VerificationDock.tsx:255`), и запись коннектора
(`SourceLine.tsx`), и `Document.source`. По глоссарию: цитата → «сноска», документ →
«документ», запись коннектора → «файл». Правка затрагивает тексты и 12+ тестов с `name:` —
поэтому отдельная фаза и отдельное решение (см. §5).

DoD: в `apps/web/src` нет «источник» в значении цитаты; тесты обновлены; `docs/DESIGN.md`
§13 дополнен строкой словаря.

### N5. `labs`: легенда вместо переименования (0.5 дня)

`labs/README.md`: таблица префиксов (`deep_` — deep policy / GRPO-стенд, `sft_` — сборка
датасета, `lfm3_` — адаптер LFM3, `fb_` — firebat, `rr_` — rerank, `agy_` — Gemini-шим,
`f2_`/`mac_` — туннели, `golden_` — golden-set, `sufficiency_` — порог достаточности),
правило «новый файл наследует префикс семейства», и список имён, которые историчны и не
переименовываются. Плюс `NM03`: новый файл в `labs/` без одного из префиксов — предупреждение
(не ошибка: зона экспериментов).

DoD: человек, не писавший `labs/`, находит нужный скрипт за минуту.

### N6. Гейты и уборка (2 дня)

1. `scripts/naming_check.py` + `make naming` (входит в `make check`): `NM01` префикс env,
   `NM02` написание `OcrRag`, `NM03` labs-префикс, `NM04` суффикс по слою (модель в
   `services/...views*.py` обязана кончаться на `*View`/`*Result`/`*Stat`), `NM05` термин
   из запрещённых синонимов как имя класса/функции (AST, не греп — докстринги не считаются),
   `NM06` каждый термин глоссария имеет определение, `NM07` `docs/adr/` без дырок и без
   файлов не-`.md`.
2. `packages/core/tests/test_naming_rules.py` — по образцу `test_arch_rules.py`: «правило,
   которое не умеет падать, — декорация».
3. Таблица `docs/ARCHITECTURE.md` → «Fitness functions»: строка про `NM01–NM07` (в таблицу
   `ARCH` не добавляем — это не архитектура слоёв).
4. Уборка `docs/adr/`: `0068-ci-step.diff` → `docs/plans/ci-step.diff` (ссылки в
   `0084-picture-stand.md:95` и `s3-picture-stand.md:76` обновить), дырки `0079–0082`
   объявить историческими в шапке `docs/plans/naming.md` и проверять `NM07` только на
   «нет дырок **после** последнего принятого номера».

DoD: `make naming` краснеет на каждом из семи нарушений в самотестах; на `main` — зелёный.

## 4. Метрики (что считаем «чисто»)

| Метрика | Сейчас | Цель |
|---|---|---|
| вхождений `OCRRAG_` вне глоссария | 43 | 0 |
| идентификаторов из banned-списка (`fragment`, `passage`, `doc`, `dialogue`, `conversation`) | 16+11+… | 0 в `packages/*/src`, `services/src`, `apps/*/src` |
| wire-модели `services` без суффикса `*View`/`*Result`/`*Stat` | 13 | 0 |
| классов в `Document*` | 11 | 8 (без потери смыслов) |
| одно имя в двух слоях | 1 (`DocumentChunks`) | 0 |
| файлов компонентов вне `PascalCase` | 6 | 0 |
| терминов в `docs/GLOSSARY.md` | 0 | ≥ 24 |
| правил нейминга без гейта | 7 | 0 |

## 5. Открытые решения (нужен владелец, до старта N0)

- [ ] **`Spec` → `Model`**: имя `Model` короткое, но `pydantic.BaseModel` рядом — не путает
      ли? Альтернатива `FrozenModel` (точнее, длиннее).
- [ ] **`IngestResult` уже есть в ядре** (`types.py:226`), а в `services` — `IngestReport`.
      После N3 станет два `IngestResult` в разных пакетах: оставить пару
      «ядро `IngestResult` / сервис `IngestView`» или развести как
      `IngestOutcome` (ядро, внутреннее) и `IngestResult` (сервис, наружу)?
- [ ] **Русское «источник»** (N4b): меняем тексты (сноска/документ/файл) или оставляем
      двусмысленность до следующего релиза UI?
- [ ] **`*View` в OpenAPI**: принимаем, что `schema.d.ts` переименовывается (клиент наш,
      версия пути не нужна), или вводим `title=` для совместимости (тогда N3 дороже)?
- [ ] **Заголовок `x-ocrrag-csrf`**: оставляем как канон написания или переименовываем вместе
      с N1 (несовместимо для старой вкладки — значит нет).

## 6. Порядок и зависимости

```
N0 (словарь+ADR) ─┬─ N1 (префикс)  ──┐
                  ├─ N4 (веб)      ──┤
                  ├─ N5 (labs)     ──┼─ N6 (гейты NM01–NM07)
                  ├─ N2 (ядро)  ──┐  │
                  └─ N3 (services)┤──┘
                                  └─ N4b (русский словарь, по решению)
```

N2 и N3 нельзя вести параллельно с другой сессией: `ARCH013` требует scope, а scope
`packages/**` принадлежит S1 (`docs/CONVENTIONS.md`, «Границы владения»). Практический
порядок — N0 → N1 → N6 (гейты на текущем состоянии, с xfail-ратчетом на известные
нарушения) → N4 → N2 → N3 → N5 → N4b.

## 7. Риски

| Риск | Как снимаем |
|---|---|
| Механический дифф на 47 классов ломает чужую ветку | N2 только от актуального `main`, перед ней — сообщение в `docs/tasks`; PR ≤15 файлов |
| `schema.d.ts` дрейфует, `ui-check` красный | N3 всегда вместе с `make ui-types` и правкой `types.ts` в том же PR |
| Переименование задело JSON | тест в `docs_check`/`api`: набор `properties` из `openapi.json` на `main` = на ветке (сравнение множеств имён полей, не компонентов) |
| Правила гейта мешают `labs/` | `NM03` — предупреждение, `labs/` в исключениях `NM05` |
| Глоссарий расходится с кодом | `NM05` читает banned-список **из** `docs/GLOSSARY.md` — один источник, а не два |
| «Идеальный нейминг» превращается в недельный рефакторинг ради вкуса | каждая фаза закрывается метрикой из §4, а не ощущением |

## 8. Оценка

| Дорожка | Оценка |
|---|---|
| N0 словарь + ADR | 1–2 дня |
| N1 префикс | 0.5 дня |
| N6 гейты + уборка ADR | 2 дня |
| N4 веб | 1–2 дня |
| N2 ядро | 3–5 дней |
| N3 `services` | 3–4 дня |
| N5 labs | 0.5 дня |
| N4b русский словарь | 2–3 дня |
| **Итого** | **≈ 2 недели** (N4b откладывается отдельно) |

## Приложение А: координаты находок

| Находка | Где |
|---|---|
| `OCRAG_` vs `OCRRAG_` | `labs/searcher_run.sh:20`, `labs/sft_rig.py:12`, `labs/lexical_bm25.py:51`, `packages/plugin-embed-llamacpp/tests/test_live_embed.py:77`, `packages/plugin-rerank-llamacpp/tests/test_live_rerank.py:31`, `packages/plugin-contextualizer-llm/tests/test_live_contextualizer.py:21` |
| `Spec` как база | `packages/core/src/ocrrag_core/types.py:58` |
| `Spec` как пайплайн | `packages/core/src/ocrrag_core/spec.py:42` (`PipelineSpec`), `apps/cli/src/ocrrag_cli/options.py:32` (`OCRAG_SPEC`) |
| `DocumentChunks` дубль | `packages/core/src/ocrrag_core/types.py:291` / `services/src/ocrrag_services/views.py:401` |
| `DocumentPage` vs `DocumentPages` | `services/src/ocrrag_services/views.py:366` / `services/src/ocrrag_services/page_views.py:135` |
| `*Report` | `services/src/ocrrag_services/views.py:129,186,194,218,232,272` |
| `*Info` | `services/src/ocrrag_services/views.py:42,47,93,288` |
| `naming.py` | `services/src/ocrrag_services/naming.py:1` |
| `plain` в трёх смыслах | `packages/core/src/ocrrag_core/plain.py:1`, `packages/plugin-answerer-plain/`, `labs/plain_from_deep.py` |
| `hit`/`fragment` в CLI | `apps/cli/src/ocrrag_cli/commands/ask.py:4,42` |
| «источник» = цитата | `apps/web/src/components/VerificationDock.tsx:255` |
| «источник» = запись коннектора | `apps/web/src/components/SourceLine.tsx:70`, `services/src/ocrrag_services/views.py:47` |
| сессия/диалог/чат | `services/src/ocrrag_services/sessions.py:64` (`ChatService`), `apps/web/src/components/AppLayout.tsx:237` |
| файлы вне `PascalCase` | `apps/web/src/components/{attach,blocks,panel,panelPlace,select}.tsx`, `button.ts` |
| `Marker.tsx` экспортирует `Text` | `apps/web/src/components/Marker.tsx:9` |
| `ui.tsx` — 12 экспортов | `apps/web/src/components/ui.tsx` |
| ADR без `.md` | `docs/adr/0068-ci-step.diff` |
| дырки в нумерации ADR | `docs/adr/0079`…`0082` отсутствуют |
| `X-Ocrrag-CSRF` | `apps/api/src/ocrrag_api/routes/auth.py:19` |
