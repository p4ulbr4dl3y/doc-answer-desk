# HTTP API

Один процесс, один `PipelineService`, один namespace. Спецификация - OpenAPI по адресу
`/schema/openapi.json` (генератор веб-клиента читает его через `scripts/export_openapi.py`);
`/schema/swagger` и `/schema/redoc` - тот же документ для человека, за тем же токеном.
Спецификация - контракт, а не пересказ: у каждой операции есть `operationId`, группа и
перечень отказов, а схема ошибки одна на все роуты. Решения: ADR-0018 (Litestar, 202 +
jobs), ADR-0021 (auth), ADR-0033 (загрузка, удаление, scan, журнал заданий), ADR-0070
(схема, `X-Request-ID`, `304`, готовность и ёмкость очереди), ADR-0071 (версия пути и окно
совместимости).

## Версии

Все операции живут под `/v1`; спецификация описывает только это написание. Старое, без
версии, отвечает тем же обработчиком - это алиас, а не вторая реализация, - и закрывается
через год:

| заголовок | значение |
|---|---|
| `Deprecation` | `@1794009600` - момент объявления, RFC 9745 |
| `Sunset` | `Sun, 07 Nov 2027 00:00:00 GMT` - дата, после которой алиас выключается, RFC 8594 |
| `Link` | `</v1/ask>; rel="successor-version"` - куда переехало |

Заголовки приходят на любом ответе алиаса, включая `401` и `429`: отказ по старому адресу
- такой же повод переехать, как и успех. У `/v1` этих заголовков нет. Обе даты -
константы в `apps/api/src/ocrrag_api/versioning.py`, а не настройка: перенос окна - это
изменение кода с диффом, тестом и ревью, а не переменная окружения, которую можно
передвинуть молча.

Пробы `/healthz` и `/readyz` отвечают и под `/v1`, и в корне - и там, и там без заголовков
устаревания и без токена. Корневое написание не исчезнет: путь пробы - это конфигурация
балансировщика, а не клиент, который читает примечания к релизу. `/info` отвечает в обоих
написаниях, но в режиме `token` требует токен: он называет корпус, namespace, отпечаток
индекса и плагины, то есть описывает деплой, а балансировщику не нужен (ADR-0074 §2).

## Аутентификация

`/v1/healthz` и `/v1/readyz` открыты всегда; `/v1/info` открыт только в режиме `off`
(loopback), а в режиме `token` требует токен, как и всё остальное. `Authorization: Bearer <token>`
нужен в режиме `token`; в режиме `off` (только loopback) действует локальный principal со
всеми правами. Scope проверяется в use case до дорогой работы, а не в роутере.

Токен из `OCRAG_AUTH_TOKENS_FILE` по умолчанию получает `ask`, `search`, `ingest`,
`sessions:read`, `sessions:write` - и **не** получает `keys:admin`: бессрочный файл не то
место, где хранится право выпускать ключи (ADR-0074 §2). Администрирование ключей - ключ,
созданный через API, у которого есть имя, срок и аудит. Старое поведение возвращается
явным `OCRAG_AUTH_SCOPES`. Файл обратно совместим: каждая непустая строка — `<token>`
или `<token> expires=<RFC3339> scopes=<csv>`; например `bootstrap expires=2027-04-01T00:00:00Z
scopes=ask,search`. Неуказанные `scopes` наследуют `OCRAG_AUTH_SCOPES`, дата с истёкшим сроком
даёт `401` и безопасную audit-строку с fingerprint, не с секретом.

Для браузера `GET /v1/auth/csrf` выдаёт double-submit значение. При вводе ключа клиент
отправляет `POST /v1/auth/refresh` с `Authorization: Bearer …` и тем же значением в
`X-Ocrrag-CSRF`; ответ ставит HttpOnly `SameSite=Lax` cookie и возвращает bearer только
в JSON, чтобы вкладка держала его в памяти. После reload тот же `POST` использует cookie
без Authorization и возвращает bearer вкладке. CLI/API bearer-контракт не меняется.

| scope | что открывает |
|---|---|
| `ask` | `POST /v1/ask`, `POST /v1/ask/stream` |
| `search` | `GET /v1/documents`, `GET /v1/documents/{id}/chunks`, `/pages`, `/review`, `/pages/{index}/layout`, `/image`, `/raw`, `POST /v1/search` |
| `ingest` | `POST /v1/documents`, `PATCH /v1/documents/{id}`, `DELETE /v1/documents/{id}`, `/reindex`, `/reread`, `PUT`/`DELETE /v1/documents/{id}/pages/{index}/layout`, `GET /v1/sources`, `POST /v1/sources/scan`, `POST /v1/ingest`, `/v1/jobs` |
| `sessions:read` | `GET /v1/sessions`, `GET /v1/sessions/{id}` |
| `sessions:write` | `PATCH /v1/sessions/{id}`, `DELETE /v1/sessions/{id}` |
| `keys:admin` | `GET`/`POST /v1/keys`, `GET`/`PATCH`/`DELETE /v1/keys/{id}`, `POST /v1/keys/{id}/rotate`, `GET /v1/keys/audit` |

`POST /v1/documents/{id}/pages/{index}/recognize` и `POST /v1/documents/{id}/pages/{index}/reread`
требуют оба scope: `search` (ответ - текст документа) и `ingest` (вызов пишет разметку или
тратит OCR). Проверка идёт до дорогой работы.

`GET /v1/me` возвращает `{kind, scopes, name}`: клиент скрывает действия, которые ему
недоступны, вместо того, чтобы ловить 403. `kind` - `local` или `token`; `name` - имя ключа,
если запрос пришёл с ключом, иначе `null`.

## Сервер

| метод | путь | ответ |
|---|---|---|
| `GET` | `/v1/healthz` | `{status: "ok"}` - процесс жив, плагины не трогаются |
| `GET` | `/v1/readyz` | `{status: "ready"}` или `503 {status: "not_ready", reason}` |
| `GET` | `/v1/info` | `{corpus, corpus_version, namespace, index_hash, pipeline_hash, stages[], escalation}` |
| `GET` | `/v1/me` | `{kind, scopes, name}` |
| `GET` | `/v1/auth/csrf` | `{csrf_token}` + double-submit cookie |
| `POST` | `/v1/auth/refresh` | `X-Ocrrag-CSRF` + bearer при первичном входе (далее cookie); ответ: `{access_token}` + HttpOnly cookie |

`/v1/readyz` не верит тому, что lifespan когда-то прошёл: он задаёт пайплайну вопрос,
который тот обязан вычислить (страницы документа `0000…`), и ждёт не дольше двух секунд.
Мёртвый store, зависший плагин и несобранный пайплайн дают `503` с `reason` (`pipeline`,
`timeout`); причина названа, потому что `unhealthy` без неё не отличим от «ещё стартую».
Ответ кешируется на секунду, а маршрут не требует токена и не называет namespace - иначе проверка здоровья
превращается в бесплатный способ нагрузить store.

`/v1/info` - HTTP-двойник `ocrrag doctor`: идентичность пайплайна, без внутренностей плагинов.
`stages[]` - `{port, plugin}`; `escalation` - плагин второго ответчика, пустая строка, если
пайплайну эскалировать некуда. Клиент узнаёт о глубоком поиске здесь, до вопроса:
`escalation: "auto"` в `/v1/ask` легален и против одноответного пайплайна, но не делает
ничего, поэтому ручка рисуется по `escalation`, а не по факту, что поле принято.

## Документы

| метод | путь | тело / параметры | ответ |
|---|---|---|---|
| `GET` | `/v1/documents` | `limit` (1…200), `after` (курсор `document_id`), `q` (до 200 символов), `sort` (`id`, `title`, `pages`, `chunks`), `origin`, `attrs` | `{namespace, documents[], total, next_after, facets}` |
| `POST` | `/v1/documents` | `multipart/form-data`: `file` (поддерживаемые форматы ниже), `title` (необязательно) | `202 {job_id, state}` |
| `POST` | `/v1/documents/uploads` | multipart: повторяемое `files`, `titles` — JSON-массив строк в том же порядке | `202 {job_id, state}` |
| `POST` | `/v1/documents/batch` | `{action, document_ids[], attrs?}` | `202 {job_id, state}` |
| `PATCH` | `/v1/documents/{id}` | `{title?, attrs?}` | `{document_id, chunks, page_from, page_to, source, source_name, content_hash, title, title_source, heading, origin, attrs}` |
| `DELETE` | `/v1/documents/{id}` | - | `{namespace, document_id, chunks}` |
| `POST` | `/v1/documents/{id}/reindex` | - | `{namespace, document_id, chunks}` |
| `POST` | `/v1/documents/{id}/reread` | - | `202 {job_id, state}` |

`document` в списке и читателе - это данные стора: `title` (что показывать),
`title_source` (`uploader` или `ocr`), `heading` (всегда OCR-заголовок), `origin`
(`connector`, `upload`, `path`). Клиент не выводит имя из `source`, хеша или текста.

`origin` можно повторять (любое из значений `connector`, `upload`, `path`, `unknown`);
`attrs` повторяется в виде `key=value` (должны совпасть все). `facets` возвращает
доступные значения фильтров.

`q` ищет подстроку без учёта регистра в `title`, `source_name`, `source` и `heading`;
`sort` упорядочивает уже отфильтрованное множество (`id` - порядок курсора по умолчанию,
`title` - по имени, `pages` и `chunks` - по убыванию). Оба параметра применяются до
курсора: `total`, `next_after` и страницы описывают одно и то же множество, поэтому
поиск по большому корпусу не обрывается на первой загруженной странице.

`POST /v1/documents`:

- поддерживаются PDF, PNG, JPEG, WebP, TIFF, BMP, DOCX, XLSX, CSV, Markdown и TXT;
  бинарный тип определяется по сигнатуре, текстовые форматы — по UTF-8 и имени.
  Неподдерживаемый формат отклоняется с `422 UnsupportedFormat` до создания задания;
- лимит - 64 МиБ (`MAX_UPLOAD_BYTES`); `request_max_body_size` даёт запас на multipart;
- байты сохраняются content-addressed (`data/uploads/<aa>/<sha256>`) до ответа `202`,
  поэтому рестарт не теряет уже отправленный файл;
- повторная загрузка тех же байтов возвращает существующий документ через задание, без
  повторного OCR; имя и заголовок первого ingest побеждают.

```bash
curl -sS -X POST http://127.0.0.1:8000/v1/documents \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@scan.pdf;type=application/pdf" \
  -F "title=Договор аренды № 14"
```

`POST /v1/documents/uploads` принимает 1…200 файлов и JSON-строку `titles` с таким же
числом заголовков (пустые допустимы). Лимит 64 МиБ действует на каждый файл, но общий
лимит тела запроса — 66 МиБ вместе с multipart-оболочкой. Если проверка файла не прошла,
задание не создаётся; уже сохранённые при подготовке байты могут остаться в blob-хранилище.

`POST /v1/documents/batch` ставит одно best-effort задание для 1…200 различных ID.
`action: "tag"` требует непустые значения `attrs`, `"untag"` — пустые значения для
удаляемых ключей, `"delete"` не принимает теги. Успехи не откатываются при ошибках:
проверяйте `state` и `failures` через `/v1/jobs/{id}`. Массовое удаление необратимо.

`DELETE` - жёсткое удаление из индекса, канонического стора, блобов и кеша страниц;
версии правок документа забываются (ADR-0062). Неизвестный id и повторное удаление дают
`404 NotFound`. Старые цитаты в сессиях сохраняют свой сниппет; читатель удалённого
документа отдаёт `page_count: 0` и пустые `pages`.

`PATCH /v1/documents/{id}` меняет имя и теги без переиндексации:

- `title` (1…300 символов после нормализации) заменяет отображаемое имя и ставит
  `title_source: uploader`; `heading` остаётся OCR-заголовком. Пустое имя отклоняется
  (`400`), а не откатывается молча к OCR;
- `attrs` - слияние: меняются только названные ключи, пустое значение удаляет тег. Лимиты -
  32 тега, ключ и значение до 64 символов; невалидный тег даёт `400`;
- ответ - свежая строка корпуса, поэтому клиенту не нужен повторный `GET`. Неизвестный id -
  `404`, как у удаления.

`POST /v1/documents/{id}/reindex` пересобирает чанки из страниц, которые уже лежат в store,
включая человеческие правки, и не запускает OCR. Это путь после правки разметки: страница и
цитаты уже показывают исправление, а поиск догоняет по этой команде. Ответ сообщает, сколько
чанков записано; неизвестный id - `404`.

`POST /v1/documents/{id}/reread` ставит задание `kind: reread`, которое читает заново каждую
страницу одного документа поверх исходных байтов. Страницы, исправленные человеком, не
перечитываются; задание сообщает их число в `documents[].kept`. Это очередь, а не один
вызов: документ - это сотни OCR-запросов.

## Чтение и правка разметки

| метод | путь | тело / параметры | ответ |
|---|---|---|---|
| `GET` | `/v1/documents/{id}/chunks` | `page_from`, `page_to` (нулевые, включительно) | `{namespace, document_id, source, chunks[]}`: `{chunk_id, document_id, page_from, page_to, text}` |
| `GET` | `/v1/documents/{id}/pages` | `page_from`, `page_to` | `{namespace, document_id, source, source_name, content_hash, media_type, title, title_source, heading, origin, page_count, pages[]}` |
| `GET` | `/v1/documents/{id}/review` | - | `{namespace, document_id, pages[], checked, corrected}` |
| `GET` | `/v1/documents/{id}/pages/{index}/layout` | - | `{index, revision, blocks, reindex_required, author}` |
| `PUT` | `/v1/documents/{id}/pages/{index}/layout` | `{page, expected_revision}` | `{index, revision, blocks, reindex_required, author}` |
| `DELETE` | `/v1/documents/{id}/pages/{index}/layout` | `expected_revision` (обязателен) | `{index, revision, blocks, reindex_required, author}` |
| `POST` | `/v1/documents/{id}/pages/{index}/recognize` | `{box: [x0, y0, x1, y1]}` | `{namespace, document_id, index, box, blocks[]}` |
| `POST` | `/v1/documents/{id}/pages/{index}/reread` | - | `{namespace, document_id, index, blocks[], chunks}` |
| `GET` | `/v1/documents/{id}/pages/{index}/image` | `max_side` (64…2400, по умолчанию 1600) | WebP-байты |
| `GET` | `/v1/documents/{id}/raw` | - | исходные байты скана (PDF, PNG, JPEG, WebP, TIFF, BMP; для других форматов — 415) |

`pages[]` - канонический документ, а не окно чанков: `{index, width, height, blocks[]}`, где
блок - `{block_id, type, text, bbox, tables[]}`, таблица - `{rows[]}`, строка - `{cells[]}`,
ячейка - `{text, rowspan, colspan, header}`. `chunks[]` - то, что проиндексировано, и его
окно выбирает чанки с пересечением страниц. Оба окна нулевые и включительные; неизвестный
документ - пустой список, а не `404` (ADR-0029, ADR-0031).

`/review` - очередь сомнений, а не отчёт по всем страницам: `pages[]` содержит
`{index, reasons[], words, note, revision}`. `reasons` - `empty`, `order`, `text`, `boxes`;
`words` и `note` - готовые формулировки для строки; `revision: 0` значит, что страница ещё
машинная, а положительная ревизия - что её правил человек. `checked` - сколько страниц
просмотрел отчёт, `corrected` - сколько из них человеческие.

Правка - это версия страницы, а не патч (ADR-0044):

- `GET .../layout` отдаёт ревизию, которую обязан прислать `PUT`, и число блоков; сами блоки
  не дублируются - их уже вернул `/pages`;
- `PUT` принимает страницу в той же форме, что отдал `/pages` (`page`), и
  `expected_revision`. Устаревшая ревизия - `409 LayoutConflict`; `page.index` вне пути или за
  пределами документа - `400`; неизвестный документ - `404`;
- `DELETE .../layout?expected_revision=N` возвращает машинную разметку; версия исчезает,
  строка аудита остаётся. Нет правки или ревизия не та - `404`/`409`;
- `reindex_required: true` в ответе `PUT`/`DELETE` говорит, что чанки ещё построены по старому
  чтению: страница и цитаты уже исправлены, поиск догоняет через `/reindex`;
- `recognize` читает прямоугольник в единицах страницы и ничего не пишет: ответ - текст,
  который человек может принять через `PUT`. `reread` перечитывает одну страницу и заменяет
  только машинное чтение; страницу, исправленную человеком, он отклоняет (`400`), а
  отсутствующую - `404`.

`image` отдаёт страницу как WebP с `ETag` и `Cache-Control: private, max-age=31536000,
immutable`: URL адресует хеш источника, номер страницы и длинную сторону. `raw` отдаёт
исходный файл без перекодирования; тип определяется по байтам, поэтому не-PDF/PNG/JPEG -
`415`, а недоступный источник - `410 SourceGone`.

Оба маршрута понимают `If-None-Match`: совпавший `ETag` - это `304` без тела. Байты
адресованы хешем, поэтому совпадение тега означает, что копия клиента текущая; повторно
возвращать те же мегабайты незачем. Несовпавший или отсутствующий тег - обычные `200`.

## Источники и индексация

| метод | путь | тело | ответ |
|---|---|---|---|
| `GET` | `/v1/sources` | - | `{namespace, connector, location, sources[]}`: `{uri, document_id, title, pages, chunks, size}` |
| `POST` | `/v1/sources/scan` | - | `{namespace, scanned_at, added[], changed[], unchanged[], missing[]}` |
| `POST` | `/v1/ingest` | `{paths[], sources[]}` (не более одного; пусто - весь корпус) | `202 {job_id, state}` |
| `GET` | `/v1/jobs` | - | `{jobs[]}` этого вызывающего, новые сверху |
| `GET` | `/v1/jobs/stream` | `poll` (0…30, по умолчанию 0.5) | SSE: `snapshot` при подключении, затем `state`, `stage`, `processed` |
| `GET` | `/v1/jobs/{id}` | - | `{job_id, state, kind, targets[], current, stage, total, processed, error, retry_of, failures[], created_at, started_at, finished_at, documents[]}` |
| `POST` | `/v1/jobs/{id}/cancel` | - | `202 {job_id, state, ...}`: `cancelled` или `running` до следующего await |
| `POST` | `/v1/jobs/{id}/retry` | - | `202 JobStatus` нового job; `409 JobConflict`, если повтор уже идёт или job не повторяем |

`GET /v1/sources` связывает адрес с документом, который за ним стоит: `document_id` пуст,
пока индекса нет, и называет документ, как только он появился. `title`, `pages` и
`chunks` скопированы из сохранённого документа и пусты для неиндексированного источника;
`size` - атрибут discovery, `0` значит «коннектор не сообщил размер». `connector` и
`location` называют плагин и его корень, если он задан: список приходит со своим адресом,
а не догадкой клиента. Связь идёт по адресу, поэтому список ничего не скачивает и
открывается мгновенно даже с удалённым коннектором. Байты сравнивает только
`POST /v1/sources/scan`, и это явное действие. `scanned_at` ставит сервер: время сверки -
факт, а не состояние клиента.

`POST /v1/sources/scan` ничего не меняет: он фетчит источники, хеширует их и классифицирует.
`unchanged` - байты уже в индексе; `changed` - uri индексирован с другим хешем; `added` -
ни то, ни другое; `missing` - коннекторный документ, которого больше нет в discovery
(кроме id из `changed`/`unchanged`: переименование не считается удалением). Клиент сам
решает, что индексировать и что удалять.

`POST /v1/ingest` называет работу не более чем одним способом:

- нет тела, `{}` или пустые `paths`/`sources` - индексация всего корпуса коннектора, как
  `ocrrag index`; задание получает `kind: corpus`;
- `sources` - конкретные uri коннектора (`kind: sources`);
- `paths` - файлы и каталоги на хосте (`kind: paths`), доступны только локальному
  principal: токен получает `403`, потому что иначе он прочитал бы файл, который назвал;
- оба списка непустые - `400`: порядок двух потоков ингеста не должен становиться частью
  контракта;
- пустой коннектор не создаёт пустое задание: `corpus`-job завершается `failed` с
  `ConfigError`, потому что индексировать нечего.

`reread` - не вход `/v1/ingest`, а отдельный роут документа; его задание имеет `kind: reread`.
`upload` создаётся только `POST /v1/documents`.

Ёмкость очереди ограничена: незавершённых заданий (`queued` и `running`) не больше
`MAX_PENDING_JOBS = 32` на процесс, считая всех вызывающих. Следующий `POST /v1/ingest`,
`POST /v1/documents` и `POST /v1/jobs/{id}/retry` получает `429 JobQueueFull` с
`Retry-After: 30` - до записи байтов и до появления задания в журнале. Один воркер
обещает *когда*: за пределом глубины очередь не обещает ничего, и честнее отказать, чем
принять файл в бесконечную память.

Задание - файл `<jobs_root>/<id>.json` (version 2), записываемый атомарно при каждом
изменении состояния. Журнал хранит единицы работы (`pending`, `running`, `done`,
`failed`); `total` и `processed` считаются по ним. После рестарта `queued`/`running`
возвращаются в очередь, `done` и `failed` единицы не повторяются; попыток процесса не
больше трёх. `MAX_JOBS = 100` ограничивает только завершённую историю. Журнал v1
читается и мигрирует в памяти (ADR-0037).

`kind` (`upload`, `sources`, `paths`, `corpus`, `reread`) и `targets` описывают цель
задания данными; формулировки остаются клиенту. `current` - файл или uri, который читается
сейчас, пустой между документами и после завершения. `stage` - шаг пайплайна для `current`
(`ocr`, `chunking`, `contextualizer`, `embedding`, `indexing`); клиент переводит токен в
слова, а пустая строка значит «шаг не объявлен». `POST /v1/jobs/{id}/cancel` прерывает
текущий OCR через cancel scope: `queued` становится `cancelled` сразу, `running` - на
следующем await. Повторная отмена идемпотентна, завершённое задание даёт `409 JobConflict`.
Отмена записывается в журнал (`cancel_requested`), поэтому после рестарта отменённое
задание не возобновляется.

`state` завершённого задания: `done` - все файлы готовы, `partial` - часть готова и
часть провалилась, `failed` - не готов ни один. `failures[]` содержит `{target, error}`
для файлов, которые не попали в индекс. `retry_of` пуст у обычного задания и называет
родителя у повтора. `POST /v1/jobs/{id}/retry` создаёт новый job только из `failed` и
`pending` единиц; родитель остаётся неизменным, а успешные документы не обрабатываются
заново. Повторяются только `failed`/`partial`; отменённое и завершённое задание дают
`409 JobConflict`.

## Поиск и ответы

| метод | путь | тело | ответ |
|---|---|---|---|
| `POST` | `/v1/search` | `{query, k?, candidates?, document_ids?, max_per_document?}` | `{namespace, hits[]}` |
| `POST` | `/v1/ask` | `{query, session?, document_ids?, k?, candidates?, max_per_document?, escalation?}` | `{namespace, answer, session}` |
| `POST` | `/v1/ask/stream` | то же | SSE: `step`, `hits`, `delta...`, `answer`; при сбое - `error` |

`/v1/search` возвращает те же хиты, что видит answerer, без генерации ответа: это инструмент
проверки retrieval. Хит - `{chunk_id, document_id, page_from, page_to, text, score,
score_kind, source, snippet}`. `score_kind` (`cosine`, `lexical`, `bm25`, `rrf`, `rerank`,
`other`) говорит, с чем сравним `score`; `snippet` - окно `text` вокруг совпадения, а
`source` - uri документа из store, не имя плагина (ADR-0063). `k` - сколько хитов
вернуть; `candidates` - пул, который видит реранкер (по умолчанию `retrieve.k`), и `k`
его не сужает. `max_per_document` ограничивает число хитов одного документа и в
`/v1/search`, и в `/v1/ask`.
`session` минтит клиент по `SESSION_ID_PATTERN`; история хранится в `data/sessions`, а не в
процессе.

`answer` - `{text, citations[], grounding, refused, truncated, steps[], escalation, attrs}`:

- `citations[]` - `{document_id, chunk_id, page_from, page_to, snippet, source, block_ids[]}`;
  `source` - тот же uri документа, что у хита; `block_ids` связывает цитату с блоком
  скана, пустой список значит «подсветки нет»;
- `refused` - утверждение answerer о корпусе, а не догадка по формулировке: `true` -
  ответа в корпусе нет, `false` - ответ есть, `null` - answerer не сказал;
- `truncated` - модель упёрлась в лимит токенов; `grounding` - `answerer`, если цитаты
  поставил плагин, или `auto`, если их подобрал core после ответа;
- `steps[]` - `{step, kind, query, hits, duration_ms}`, где `kind` из `retrieve`,
  `tool_search`, `rerank`, `generate`, `escalate`;
- `attrs` - свободная диагностика для оператора; клиент не ветвится по её ключам.

`escalation: "auto"` разрешает второму, «глубокому» answerer запуститься, но только если
первый отказал (`refused: true`); по умолчанию `off`, потому что это второй цикл модели.
Состоявшийся запуск описан в `answer.escalation` - `{answerer, outcome, first_refusal,
prior_chunks, seconds, error}`, где `outcome` из `answered`, `refused`, `failed`. При
`failed` текст остаётся первым отказом, а `error` называет причину; `answer.grounding`
тогда не меняется.

`/v1/ask/stream` отдаёт тот же ход, что `/v1/ask`, по мере выполнения. `delta` - только новый
кусок текста, его нужно дописывать; финальный `answer` содержит полный `AskResponse`,
поэтому клиент, пропустивший все `delta`, всё равно получает ответ. Порядок фиксирован:
`step` -> `hits` -> `delta...` -> `answer`. Разрыв соединения отменяет ход: генератор
ответа останавливается, а не продолжает работу для закрытой вкладки.

Проверки, которые могут отказать до работы модели, выполняются до первого байта: пустой
или пробельный `query` даёт `400`, чужая сессия - `404`, сессия из другого `namespace` -
`400`. Новая сессия с валидным id создаётся при первом ходе, как в `/v1/ask`. Это обычный
JSON-конверт ошибки, а не `200 text/event-stream`.

Если сбой случился после открытия потока (ошибка модели, таймаут, недоступный store),
сервер отправляет последним кадром `event: error` с телом
`{"code": "<тип ошибки>", "message": "<причина>"}` и закрывает соединение. Вопрос,
который уже попал в журнал, финализируется assistant-событием с `attrs.error` = код
ошибки: диалог не остаётся с ходом без ответа.

## Сессии

| метод | путь | параметры | ответ |
|---|---|---|---|
| `GET` | `/v1/sessions` | `limit`, `before`, `q` (до 200 символов) | `{sessions[], next_before}` |
| `GET` | `/v1/sessions/{id}` | `limit`, `before` (seq) | `{session, messages[], next_before, questions_before}` |
| `PATCH` | `/v1/sessions/{id}` | `{title}` (1…80 символов) | `{session_id, title, ...}` |
| `DELETE` | `/v1/sessions/{id}` | - | `204` |

`q` ищет по имени, которое печатает список, на сервере и до курсора: история, отфильтрованная
только по загруженной странице, отвечала бы «не найдено» о диалогах, которых не видела.
`questions_before` - сколько вопросов диалог задал **до** этой страницы, поэтому нумерация
«1, 2, 3» не начинается заново после подгрузки старых сообщений.

В режиме `token` вызывающий видит только свои сессии (по subject); чужой id - `404`.
Переименование дописывает событие в журнал и не меняет заголовок файла: старый читатель
видит исходное имя, список - последнее. Удаление убирает файл целиком.

## Ключи доступа

Все маршруты требуют scope `keys:admin` (ADR-0041).

| метод | путь | тело / параметры | ответ |
|---|---|---|---|
| `GET` | `/v1/keys` | - | `{keys[], stale}` |
| `POST` | `/v1/keys` | `{name, scopes[], expires_at?}`; omitted → 90 дней | `201 {key, secret}` |
| `GET` | `/v1/keys/{id}` | - | `KeyView` |
| `PATCH` | `/v1/keys/{id}` | `{name?, scopes?, expires_at?}` | `KeyView` |
| `DELETE` | `/v1/keys/{id}` | - | `204` |
| `POST` | `/v1/keys/{id}/rotate` | - | `201 {key, secret}` |
| `GET` | `/v1/keys/audit` | - | `{events[]}` |

`KeyView` - `{id, name, hint, scopes[], status, created_at, created_by, expires_at,
revoked_at, last_used_at, usage}`. `status` - `active`, `expired` или `revoked`. `hint` -
начало и конец секрета, достаточно, чтобы найти ключ в логе, но не воспользоваться им.
`usage` - агрегаты `{requests, questions, searches, uploads, refusals}`: что ключ делал, но
не какие документы или вопросы он видел.

Секрет возвращается только в ответе `POST /v1/keys` и `POST /v1/keys/{id}/rotate` (поле
`secret`); в файле лежит лишь его дайджест, поэтому потерянный секрет не восстанавливают, а
ротируют. Ротация сохраняет `id` и права, поэтому диалоги и аудит продолжают называть тот
же ключ. `DELETE` отзывает ключ, а не стирает запись: аудит и сессии должны уметь назвать
того, кто действовал. Повторный отзыв идемпотентен, а ротация отозванного - `409 KeyConflict`.

`PATCH` различает отсутствие поля и `null`: отсутствующее поле не меняется; передать
`"expires_at": null` нельзя, поскольку ключи обязаны иметь срок. Новый ключ без даты
получает срок 90 дней; `OCRAG_KEYS_MAX_TTL_DAYS` ограничивает максимальный TTL (по умолчанию
365 дней), включая продление. Пустые `name`/`scopes`, неизвестный scope, просроченная,
беззонная или слишком дальняя дата - `400 KeyInvalid`. Сужение или отзыв последнего ключа с
`keys:admin` - `409 KeyConflict`: иначе управлять ключами станет некому. Неизвестный id -
`404`.

`GET /v1/keys` отдаёт `stale` - число живых ключей, которыми не пользовались 30 дней (ключ без
`last_used_at` считается от `created_at`, а не от эпохи). `GET /v1/keys/audit` - последние 50
событий `{at, actor, action, key_id, name, detail}`, новые сверху; журнал append-only, и
маршрута, который его очищает, нет.

## Ограничение частоты

Лимит считается на principal (`subject`) и класс маршрута, а не на IP. Алгоритм -
token bucket: корзина стартует с минутным запасом и пополняется непрерывно, а
отклонённый запрос токен не тратит. Корзины живут в памяти процесса, ключ -
`(subject, class)`, поэтому два токена не мешают друг другу.

| класс | маршруты | по умолчанию |
|---|---|---|
| `ask` | `POST /v1/ask`, `POST /v1/ask/stream` | 30/мин |
| `ingest` | `POST /v1/ingest`, `POST /v1/documents`, `POST /v1/sources/scan`, изменения документов и заданий | 10/мин |
| `read` | `GET /v1/documents`, `POST /v1/search`, `/v1/sessions`, `/v1/jobs`, `/v1/me` | 300/мин |
| `admin` | `/v1/keys` | 20/мин |
| `auth` | неудачная аутентификация (401) на любом маршруте, кроме проб | 10/мин на адрес клиента |

`/v1/healthz`, `/v1/readyz`, `/schema` и `/docs` не считаются (`/v1/info` в режиме `token`
считается как `read`). `POST /v1/ask/stream`
тратит один токен при открытии потока, а не на каждое событие. Значение `0` выключает
класс; в режиме `off` (loopback) лимиты выключены по умолчанию, а явно переданные
`RateLimitSettings` работают и там. Переопределение - `OCRAG_RATE_LIMIT_ASK`,
`OCRAG_RATE_LIMIT_INGEST`, `OCRAG_RATE_LIMIT_READ`, `OCRAG_RATE_LIMIT_ADMIN`,
`OCRAG_RATE_LIMIT_AUTH` и `OCRAG_RATE_LIMIT_MAX_BUCKETS`. Класс `auth` считает только
*отказы*: успешная аутентификация бакет не тратит, поэтому чужая опечатка в токене не
ограничивает работающий клиент. Адрес клиента берётся из ASGI socket peer; edge middleware
заменяет его значением `X-Forwarded-For` (справа налево) только если непосредственный peer
входит в `OCRAG_TRUSTED_PROXIES` (список IP/CIDR, ADR-0074 §2). Заголовки от других адресов
игнорируются, частный неназванный proxy получает одно предупреждение в логе. Token-режим
на non-loopback bind без списка доверия отказывает стартом. Loopback-клиент не троттлится;
частные адреса также учитываются, если это фактический клиент после нормализации. Число
бакетов ограничено `OCRAG_RATE_LIMIT_MAX_BUCKETS`, полностью пополнившиеся
корзины вычищаются, поэтому память не растёт вместе с числом когда-либо виденных
principal.

Превышение - `429` с `Retry-After` в секундах и обычным конвертом:
`{"error": {"code": "RateLimited", "message": "too many requests; retry later"}}`.
Тело не называет ни лимит, ни остаток корзины.

## Ошибки

Один конверт для всех отказов, и он же описан в схеме (`ErrorResponse`):

```json
{"error": {"code": "PermanentError", "message": "...", "fields": []}}
```

`code` - имя ошибки домена или каноническое имя отказа, а не класса веб-фреймворка:
`ValidationError`, `NotFound`, `MethodNotAllowed`, `PayloadTooLarge`,
`UnsupportedMediaType`, `RateLimited`, `JobQueueFull`, `JobConflict`, `KeyInvalid`,
`KeyConflict`, `LayoutConflict`, `LayoutInvalid`, `SourceGone`, `Unauthenticated`,
`Forbidden`, `TransientError`, `DeadlineExceeded`. Переименование класса в зависимости не
переименовывает провод: клиент ветвится по `code`, а не по `type(exc).__name__`.
`fields[]` заполняется только тогда, когда виновато конкретное поле тела (`{field,
message}`); у нечитаемого JSON список пуст, а `message` называет причину от парсера.

| статус | причина |
|---|---|
| `400` | `ConfigError`, `ValidationError` (включая отсутствующую multipart-часть и нечитаемый JSON), `KeyInvalid`, `LayoutInvalid` |
| `401` | нет или неверный токен, `WWW-Authenticate: Bearer` |
| `403` | у токена нет scope |
| `404` | неизвестный документ, задание, сессия или ключ; нет правки страницы; неизвестный путь |
| `405` | метод не поддержан путём; `Allow` перечисляет поддержанные |
| `409` | `JobConflict` (задание уже завершено), `KeyConflict` (последний admin или ротация отозванного), `LayoutConflict` (устаревшая ревизия) |
| `410` | `SourceGone`: текст документа цел, но исходных байтов больше нет |
| `413` | `PayloadTooLarge`: тело больше `request_max_body_size` (загрузка отклоняется до чтения в память) |
| `415` | `GET /v1/documents/{id}/raw`: исходные байты не PDF, PNG или JPEG |
| `422` | `PermanentError`, например неподдерживаемый формат загрузки |
| `429` | `RateLimited` - превышен лимит частоты; `JobQueueFull` - очередь заполнена. Оба с `Retry-After` |
| `503` | `TransientError`, `DeadlineExceeded`; с `Retry-After` |

`X-Request-ID` возвращается в каждом ответе - включая `404` и `405`, которые рождает
роутер, не доходя до обработчика, - и повторяется в логах. Ответ по старому, без версии,
пути дополнительно несёт `Deprecation`, `Sunset` и `Link` (см. «Версии»). Клиент может прислать свой
(`[A-Za-z0-9._-]`, до 64 символов): он сохраняется, а не заменяется, поэтому идентификатор
из браузера находит строку на сервере. Невалидный или отсутствующий заменяется на 16
шестнадцатеричных символов.
