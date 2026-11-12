# Тематический указатель ADR

ADR — исторические решения с контекстом, а не гарантии текущей реализации. Указатель
группирует каждую запись по основной теме; решения могут относиться к нескольким темам.
Статус и ограничения смотрите внутри записи, а актуальное поведение — в коде, тестах
и соответствующей инструкции из [карты документации](README.md).

**ADR-0078 имеет статус proposed и не принят.** Не применяйте его как действующий контракт.
Номера ADR — постоянные идентификаторы; пропуски не нужно заполнять автоматически.

## Основа, границы и архитектурные правила

- [ADR-0001](adr/0001-typed-ir.md) — typed IR, no library types across ports
- [ADR-0005](adr/0005-model-baseline.md) — baseline моделей — локальный стек, RU-first
- [ADR-0015](adr/0015-llm-transport-lib.md) — LLM-транспорт - общая библиотека, а не плагин и не базовый класс
- [ADR-0035](adr/0035-contract-versions.md) — аддитивное поле не бампает порт, новый метод - бампает
- [ADR-0053](adr/0053-one-engine-one-thread.md) — один движок — один поток: скан не роняет сервер
- [ADR-0055](adr/0055-typed-plugin-deps.md) — типизированный `PluginDeps` вместо bag из всех стадий
- [ADR-0056](adr/0056-mechanism-not-policy.md) — core - механизм, адаптеры - политика и презентация
- [ADR-0057](adr/0057-storage-ports-and-size-budget.md) — хранилища - порты, размер файла - фитнес-функция
- [ADR-0060](adr/0060-web-layers-and-size-budget.md) — фронтенд - слои, границы и бюджет размера
- [ADR-0076](adr/0076-frozen-local-backends.md) — состояние приложения живёт в services; локальные бэкенды — frozen
- [ADR-0089](adr/0089-many-sources-one-connector.md) — много источников — один коннектор с именованными точками

- [ADR-0093](adr/0093-ocr-quality-gate.md) — явный провал качества OCR блокирует индексацию
- [ADR-0094](adr/0094-thorough-reading-on-request.md) — «прочитать точно»: человек переспоривает маршрут OCR после чтения, и видно, как прочитана страница

## Хранилище, документы, задания и развёртывание

- [ADR-0002](adr/0002-store-backends.md) — store backends — pgvector primary, sqlite-vec for tests
- [ADR-0008](adr/0008-ocr-cache.md) — канонический IR OCR в Postgres, кэш внутри движка
- [ADR-0009](adr/0009-jsonl-sessions.md) — история диалога - вход answerer, журнал - JSONL
- [ADR-0020](adr/0020-index-identity.md) — идентичность индекса отделена от идентичности пайплайна
- [ADR-0024](adr/0024-store-document-stats.md) — store@2 - перечисление документов как capability стора
- [ADR-0026](adr/0026-session-read.md) — Сессии на чтение - диалог, страницы и курсоры
- [ADR-0029](adr/0029-store-source-and-chunks.md) — store@3 - имя документа и чтение цитаты
- [ADR-0031](adr/0031-canonical-document-store.md) — канонический документ и структурированные таблицы
- [ADR-0032](adr/0032-document-titles.md) — заголовок документа как данные
- [ADR-0033](adr/0033-production-ingest.md) — документ приходит из API, байты неизменяемы, задание переживает рестарт
- [ADR-0091](adr/0091-heading-is-an-offer.md) — заголовок OCR — предложение, а не название: имя документа — от человека, иначе файл
- [ADR-0092](adr/0092-one-file-of-a-job.md) — один файл задания: убрать ждущий, пропустить читаемый, назвать, прочитать заново; отменённое задание продолжается
- [ADR-0036](adr/0036-store-meta.md) — метаданные документа меняются одним методом `store`, тег живёт и в чанках
- [ADR-0037](adr/0037-job-retry.md) — повтор упавшего ingest - новый job по журналу единиц
- [ADR-0062](adr/0062-delete-cleans-derived-data.md) — удаление документа чистит производные данные, история остаётся
- [ADR-0068](adr/0068-document-stats-counters.md) — document stats as stored counters
- [ADR-0069](adr/0069-store-document-stat.md) — точечные чтения документа и по источнику
- [ADR-0095](adr/0095-document-arrival.md) — дата поступления документа переживает перечитывание; список открывается новыми
- [ADR-0073](adr/0073-production-topology.md) — продакшен-топология — compose на одной и нескольких машинах, одна Postgres на всё разделяемое

## OCR, разметка, чанки и поиск

- [ADR-0003](adr/0003-hybrid-retrieval.md) — hybrid retrieval = store lexical index + core RRF
- [ADR-0006](adr/0006-asymmetric-embedding.md) — асимметричный embedder (запрос != документ)
- [ADR-0007](adr/0007-hard-chunk-budget.md) — жёсткий бюджет чанка важнее атомарности блока
- [ADR-0011](adr/0011-ocr-parser-tolerance.md) — битая страница восстанавливается, потеря считается
- [ADR-0012](adr/0012-lexical-score-kind.md) — лексический скор помечается `lexical`, а `bm25` остаётся за настоящим BM25
- [ADR-0013](adr/0013-embed-cache.md) — кэш эмбеддингов в eval, а не в ядре
- [ADR-0014](adr/0014-retrieval-default-after-rerank.md) — дефолтный retrieval — dense + rerank, hybrid остаётся опцией
- [ADR-0016](adr/0016-context-in-text.md) — контекст чанка живёт в `text`, а не в отдельном поле
- [ADR-0019](adr/0019-bm25-over-tsvector.md) — BM25 считается по тому же `tsvector`, без ParadeDB и без второго индекса
- [ADR-0027](adr/0027-ask-retrieval-window.md) — Окно поиска у `/ask` - те же ручки, что у `/search`
- [ADR-0054](adr/0054-a-block-s-kind-is-refined-by-its-text.md) — вид блока уточняется по его тексту
- [ADR-0059](adr/0059-paddle-layout.md) — paddle-разметчик - каскад layout + таблицы, а не один VLM
- [ADR-0063](adr/0063-retrieval-pool-and-hit-source.md) — пул реранкера не зависит от окна, `source` - uri документа
- [ADR-0065](adr/0065-corpus-filters-on-server.md) — фильтры корпуса - параметры сервера, фасеты - по всему корпусу
- [ADR-0066](adr/0066-rerank-context-sized-to-fragment.md) — контекст реранкер-сервера равен длинному фрагменту, а не значению по умолчанию
- [ADR-0067](adr/0067-rerank-score-cache.md) — кэш скоров реранкера в eval, а не в плагине
- [ADR-0086](adr/0086-a-searcher-does-not-answer.md) — искатель не отвечает - `finish_search` и режим `mode: search`
- [ADR-0087](adr/0087-v2-is-the-one-world.md) — мир v2 `ba85939c` — единственный, на котором учат и меряют
- [ADR-0088](adr/0088-format-fidelity.md) — fidelity форматов — полнота извлечения и учёт потерь в `Document.attrs` без бампа `ocr@2`

## API, CLI, авторизация и безопасность

- [ADR-0018](adr/0018-http-api.md) — HTTP API - Litestar, in-process jobs, sessions через use case
- [ADR-0021](adr/0021-auth-boundary.md) — Аутентификация и авторизация - граница приложения
- [ADR-0022](adr/0022-read-only-retrieval.md) — Read-only retrieval - отдельный scope, лимиты в use case, k и candidates
- [ADR-0023](adr/0023-http-surface-hygiene.md) — Гигиена HTTP-поверхности - один конверт ошибок, границы списков, наблюдаемость
- [ADR-0025](adr/0025-documents-and-ingest-inputs.md) — Документы и входы ingest - то, что клиент не мог узнать
- [ADR-0041](adr/0041-keys-are-objects.md) — ключ — объект, а не строка в файле
- [ADR-0070](adr/0070-schema-is-the-contract.md) — спецификация — контракт, а не пересказ роутов
- [ADR-0071](adr/0071-version-in-the-path.md) — версия в пути и окно, у которого есть дата
- [ADR-0072](adr/0072-a-terminal-is-a-contract.md) — терминал — это контракт
- [ADR-0074](adr/0074-security-hardening.md) — усиление безопасности — fail-closed по умолчанию, секреты со сроком, недоверенный ввод в изоляции
- [ADR-0075](adr/0075-tenancy-row-acl.md) — тенантность — владелец документа как данные, обязательный фильтр и RLS вторым слоем
- [ADR-0077](adr/0077-web-vocabulary-is-generated.md) — словарь провода генерируется из Python, а не переписывается в вебе
- [ADR-0078](adr/0078-answer-text-is-a-log.md) — текст ответа — это лог, а читаемое тело — отдельное поле

## Ответы и агентный цикл

- [ADR-0004](adr/0004-agentic-rag.md) — plain and agentic RAG share one pipeline shape
- [ADR-0010](adr/0010-agent-loop-policy.md) — политика агентского цикла - честные цитаты, прогресс и бюджет
- [ADR-0017](adr/0017-agent-turn-budget.md) — бюджет хода, честный учёт токенов и неразрушающее сжатие
- [ADR-0058](adr/0058-answerer-escalation.md) — вторая ступень ответчика по требованию
- [ADR-0061](adr/0061-grammar-as-serving-guarantee.md) — грамматика как гарантия сервинга, а не замена обучению

## Веб-интерфейс и дизайн

- [ADR-0028](adr/0028-ui-surface.md) — UI-поверхность - источники, страницы корпуса, scope и id сессии
- [ADR-0030](adr/0030-web-app.md) — веб-клиент - SPA, URL как состояние, типы из схемы
- [ADR-0034](adr/0034-web-transport.md) — браузер получает защищённые байты и потоки через `fetch`, а не через `src`
- [ADR-0038](adr/0038-design-system.md) — интерфейс — лист бумаги, набор и один маркер
- [ADR-0039](adr/0039-sign-out.md) — выход из сессии — это очистка ключа, а не переход по маршруту
- [ADR-0040](adr/0040-global-menu-glyph.md) — глобальное меню — три точки, и молчание о том, что видно
- [ADR-0042](adr/0042-access-lives-in-the-menu.md) — экран доступа — строка в глобальном меню, а не пятое слово в навигации
- [ADR-0043](adr/0043-access-is-a-list.md) — доступ читается списком, а не лентой событий
- [ADR-0044](adr/0044-corrections-edit-the-page.md) — разметку правят страницей, а не чанком
- [ADR-0045](adr/0045-a-citation-is-a-window.md) — цитата — окно вокруг сославшегося предложения
- [ADR-0046](adr/0046-a-page-is-a-window-on-the-dialogue.md) — страница — окно на диалог, а не сам диалог
- [ADR-0047](adr/0047-the-map-goes-where-the-reader-is.md) — карта идёт за читателем, а не за полем
- [ADR-0048](adr/0048-a-search-row-quotes-the-window.md) — строка поиска показывает окно вокруг совпадения
- [ADR-0049](adr/0049-a-list-is-a-column-and-a-step.md) — список документов — колонка в 48rem, а наведение — шаг к чернилам
- [ADR-0050](adr/0050-a-page-is-a-queue.md) — страница — это очередь, а зона перетаскивания — вся страница
- [ADR-0051](adr/0051-the-act-stands-in-the-head.md) — действие стоит в голове экрана, второй вопрос — в своей строке
- [ADR-0052](adr/0052-a-document-keeps-its-own-tools.md) — у документа свои инструменты, и они остаются под рукой
- [ADR-0064](adr/0064-design-system-addendum.md) — дополнение к дизайн-системе — шаг поверхности, внимание и цели
- [ADR-0083](adr/0083-one-column-and-a-visible-rule.md) — одна вертикаль, видимая линия и палитра, ведущая делами
- [ADR-0084](adr/0084-picture-stand.md) — стенд скриншотов — сцена, каталог и один лист
- [ADR-0085](adr/0085-the-list-reads-as-a-list.md) — опись читается как опись, а не как вторая таблица
- [ADR-0090](adr/0090-one-way-in.md) — один путь добавления: файл из папки ждёт в том же списке, что файл с компьютера
- [ADR-0096](adr/0096-sources-are-places.md) — источник — место: имя приходит до ответа, одна страница — одна строка, цитата открывает свой блок, Back возвращает в место
- [ADR-0107](adr/0107-icons-name-the-action.md) — иконка экономит место, но не прячет смысл: доступное имя, значение рядом со знаком, слова у последствий
- [ADR-0102](adr/0102-find-reaches-tables.md) — поиск по документу доходит до таблиц: совпадение — это место, таблица раскрывается, счётчик говорит про окно
- [ADR-0104](adr/0104-a-table-is-read-by-its-columns.md) — таблица читается по колонкам: ширину решает содержимое, шапка стоит над своими цифрами, итог отмечен, но не переезжает (заменяет ADR-0103)
- [ADR-0105](adr/0105-a-merge-is-repeated-in-the-file.md) — merge повторяется в файле, а имя едет со строкой: CSV/TSV/Markdown повторяют объединённую ячейку, Copy умеет строку и столбец
- [ADR-0106](adr/0106-a-table-is-corrected-as-a-grid.md) — таблица правится сеткой: поле на ячейку, строки и столбцы, разметка и ячейки пишутся одним действием
- [ADR-0101](adr/0101-a-cell-is-a-place.md) — выбранная ячейка — это место: режим видно, стрелки ходят по сетке, выход есть, меню сгруппировано
- [ADR-0100](adr/0100-excel-is-a-workbook.md) — Excel — это книга: число приходит числом, merge — merge-ячейкой, шапка закреплена, CSV остаётся
- [ADR-0099](adr/0099-a-table-worth-reading.md) — таблица, которую удобно читать: число — это число, шапка остаётся, коробка доступна с клавиатуры, значение можно унести
- [ADR-0098](adr/0098-a-table-is-a-table.md) — таблица — это таблица: строка помечена, merge повторяется, тултип не печатает `<td>`, у таблиц разные id
- [ADR-0097](adr/0097-a-search-row-is-a-place.md) — строка поиска — место: одно правило совпадения с `ё`/`е`, блок в адресе, «ещё N» вместо догадки

## Как поддерживать

При добавлении ADR добавьте ссылку в тематическую группу. `make docs-check` проверяет
наличие ссылок на все файлы ADR и существование целей, но не оценивает корректность
тематики, статуса, замен или содержания.
