# HTTP API

Один процесс, один `PipelineService`, один namespace. Спецификация - OpenAPI по адресу
`/schema/openapi.json` (генератор веб-клиента читает его через `scripts/export_openapi.py`).
Решения: ADR-0018 (Litestar, 202 + jobs), ADR-0021 (auth), ADR-0033 (загрузка, удаление,
scan, журнал заданий).

## Аутентификация

`/healthz`, `/readyz`, `/info` открыты. Остальное требует `Authorization: Bearer <token>`
в режиме `token`; в режиме `off` (только loopback) действует локальный principal со
всеми правами. Scope проверяется в use case до дорогой работы, а не в роутере.

| scope | что открывает |
|---|---|
| `ask` | `POST /ask`, `POST /ask/stream` |
| `search` | `GET /documents`, `/documents/{id}/chunks`, `POST /search` |
| `ingest` | `POST /documents`, `DELETE /documents/{id}`, `GET /sources`, `POST /sources/scan`, `POST /ingest`, `/jobs`, `/jobs/stream` |
| `sessions:read` | `GET /sessions`, `GET /sessions/{id}` |
| `sessions:write` | `PATCH /sessions/{id}`, `DELETE /sessions/{id}` |

`GET /me` возвращает `{kind, scopes}`: клиент скрывает действия, которые ему недоступны,
вместо того, чтобы ловить 403.

## Документы

| метод | путь | тело / параметры | ответ |
|---|---|---|---|
| `GET` | `/documents` | `limit` (1…200), `after` (курсор `document_id`), `q` (до 200 символов), `sort` (`id`, `title`, `pages`, `chunks`) | `{namespace, documents[], total, next_after}` |
| `POST` | `/documents` | `multipart/form-data`: `file` (PDF/PNG/JPEG), `title` (необязательно) | `202 {job_id, state}` |
| `DELETE` | `/documents/{id}` | - | `{namespace, document_id, chunks}` |
| `GET` | `/documents/{id}/chunks` | `page_from`, `page_to` | `{document_id, source, chunks[]}` |
| `GET` | `/documents/{id}/pages` | `page_from`, `page_to` | `{document_id, title, title_source, heading, origin, page_count, pages[]}` |

`document` в списке и читателе - это данные стора: `title` (что показывать),
`title_source` (`uploader` или `ocr`), `heading` (всегда OCR-заголовок), `origin`
(`connector`, `upload`, `path`). Клиент не выводит имя из `source`, хеша или текста.

`q` ищет подстроку без учёта регистра в `title`, `source_name`, `source` и `heading`;
`sort` упорядочивает уже отфильтрованное множество (`id` - порядок курсора по умолчанию,
`title` - по имени, `pages` и `chunks` - по убыванию). Оба параметра применяются до
курсора: `total`, `next_after` и страницы описывают одно и то же множество, поэтому
поиск по большому корпусу не обрывается на первой загруженной странице.

`POST /documents`:

- тип определяется по сигнатуре байтов; переименованный архив отклоняется с
  `422 UnsupportedFormat` до создания задания;
- лимит - 64 МиБ (`MAX_UPLOAD_BYTES`); `request_max_body_size` даёт запас на multipart;
- байты сохраняются content-addressed (`data/uploads/<aa>/<sha256>`) до ответа `202`,
  поэтому рестарт не теряет уже отправленный файл;
- повторная загрузка тех же байтов возвращает существующий документ через задание, без
  повторного OCR; имя и заголовок первого ingest побеждают.

```bash
curl -sS -X POST http://127.0.0.1:8000/documents \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@scan.pdf;type=application/pdf" \
  -F "title=Договор аренды № 14"
```

`DELETE` - жёсткое удаление из индекса и канонического стора. Неизвестный id и повторное
удаление дают `404 NotFound`. Старые цитаты в сессиях сохраняют свой сниппет; читатель
удалённого документа отдаёт `page_count: 0` и пустые `pages`.

## Источники и индексация

| метод | путь | тело | ответ |
|---|---|---|---|
| `GET` | `/sources` | - | `{namespace, connector, location, sources[]}`: `{uri, document_id, title, pages, chunks, size}` |
| `POST` | `/sources/scan` | - | `{namespace, scanned_at, added[], changed[], unchanged[], missing[]}` |
| `POST` | `/ingest` | `{paths[], sources[]}` (ровно одно из двух) | `202 {job_id, state}` |
| `GET` | `/jobs` | - | `{jobs[]}` этого вызывающего, новые сверху |
| `GET` | `/jobs/stream` | `poll` (0…30, по умолчанию 0.5) | SSE: `snapshot` при подключении, затем `state`, `stage`, `processed` |
| `GET` | `/jobs/{id}` | - | `{job_id, state, kind, targets[], current, total, processed, error, retry_of, failures[], created_at, started_at, finished_at, documents[]}` |
| `POST` | `/jobs/{id}/cancel` | - | `202 {job_id, state, ...}`: `cancelled` или `running` до следующего await |
| `POST` | `/jobs/{id}/retry` | - | `202 JobStatus` нового job; `409 JobConflict`, если повтор уже идёт или job не повторяем |

`GET /sources` связывает адрес с документом, который за ним стоит: `document_id` пуст,
пока индекса нет, и называет документ, как только он появился. `title`, `pages` и
`chunks` скопированы из сохранённого документа и пусты для неиндексированного источника;
`size` - атрибут discovery, `0` значит «коннектор не сообщил размер». `connector` и
`location` называют плагин и его корень, если он задан: список приходит со своим адресом,
а не догадкой клиента. Связь идёт по адресу, поэтому список ничего не скачивает и
открывается мгновенно даже с удалённым коннектором. Байты сравнивает только
`POST /sources/scan`, и это явное действие. `scanned_at` ставит сервер: время сверки -
факт, а не состояние клиента.

`POST /sources/scan` ничего не меняет: он фетчит источники, хеширует их и классифицирует.
`unchanged` - байты уже в индексе; `changed` - uri индексирован с другим хешем; `added` -
ни то, ни другое; `missing` - коннекторный документ, которого больше нет в discovery
(кроме id из `changed`/`unchanged`: переименование не считается удалением). Клиент сам
решает, что индексировать и что удалять.

Задание - файл `<jobs_root>/<id>.json` (version 2), записываемый атомарно при каждом
изменении состояния. Журнал хранит единицы работы (`pending`, `running`, `done`,
`failed`); `total` и `processed` считаются по ним. После рестарта `queued`/`running`
возвращаются в очередь, `done` и `failed` единицы не повторяются; попыток процесса не
больше трёх. `MAX_JOBS = 100` ограничивает только завершённую историю. Журнал v1
читается и мигрирует в памяти (ADR-0037).

`kind` (`upload`, `sources`, `paths`, `corpus`) и `targets` описывают цель задания
данными; формулировки остаются клиенту. `current` - файл или uri, который читается
сейчас, пустой между документами и после завершения. `POST /jobs/{id}/cancel` прерывает
текущий OCR через cancel scope: `queued` становится `cancelled` сразу, `running` - на
следующем await. Повторная отмена идемпотентна, завершённое задание даёт `409 JobConflict`.
Отмена записывается в журнал (`cancel_requested`), поэтому после рестарта отменённое
задание не возобновляется.

`state` завершённого задания: `done` - все файлы готовы, `partial` - часть готова и
часть провалилась, `failed` - не готов ни один. `failures[]` содержит `{target, error}`
для файлов, которые не попали в индекс. `retry_of` пуст у обычного задания и называет
родителя у повтора. `POST /jobs/{id}/retry` создаёт новый job только из `failed` и
`pending` единиц; родитель остаётся неизменным, а успешные документы не обрабатываются
заново. Повторяются только `failed`/`partial`; отменённое и завершённое задание дают
`409 JobConflict`.

## Поиск и ответы

| метод | путь | тело | ответ |
|---|---|---|---|
| `POST` | `/search` | `{query, k?, candidates?, document_ids?, max_per_document?}` | `{namespace, hits[]}` |
| `POST` | `/ask` | `{query, session?, document_ids?, k?, candidates?}` | `{answer, citations[], session}` |
| `POST` | `/ask/stream` | то же | SSE: `step`, `hits`, `delta...`, `answer`; при сбое - `error` |

`/search` возвращает те же хиты, что видит answerer, без генерации ответа: это инструмент
проверки retrieval. `session` минтит клиент по `SESSION_ID_PATTERN`; история хранится в
`data/sessions`, а не в процессе.

`/ask/stream` отдаёт тот же ход, что `/ask`, по мере выполнения. `delta` - только новый
кусок текста, его нужно дописывать; финальный `answer` содержит полный `AskResponse`,
поэтому клиент, пропустивший все `delta`, всё равно получает ответ. Порядок фиксирован:
`step` -> `hits` -> `delta...` -> `answer`. Разрыв соединения отменяет ход: генератор
ответа останавливается, а не продолжает работу для закрытой вкладки.

Проверки, которые могут отказать до работы модели, выполняются до первого байта: пустой
или пробельный `query` даёт `400`, чужая сессия - `404`, сессия из другого `namespace` -
`400`. Новая сессия с валидным id создаётся при первом ходе, как в `/ask`. Это обычный
JSON-конверт ошибки, а не `200 text/event-stream`.

Если сбой случился после открытия потока (ошибка модели, таймаут, недоступный store),
сервер отправляет последним кадром `event: error` с телом
`{"code": "<тип ошибки>", "message": "<причина>"}` и закрывает соединение. Вопрос,
который уже попал в журнал, финализируется assistant-событием с `attrs.error` = код
ошибки: диалог не остаётся с ходом без ответа.

## Сессии

| метод | путь | параметры | ответ |
|---|---|---|---|
| `GET` | `/sessions` | `limit`, `before` | `{sessions[], next_before}` |
| `GET` | `/sessions/{id}` | `limit`, `before` | `{session, messages[], next_before}` |
| `PATCH` | `/sessions/{id}` | `{title}` (1…80 символов) | `{session_id, title, ...}` |
| `DELETE` | `/sessions/{id}` | - | `204` |

В режиме `token` вызывающий видит только свои сессии (по subject); чужой id - `404`.
Переименование дописывает событие в журнал и не меняет заголовок файла: старый читатель
видит исходное имя, список - последнее. Удаление убирает файл целиком.

## Ограничение частоты

Лимит считается на principal (`subject`) и класс маршрута, а не на IP. Алгоритм -
token bucket: корзина стартует с минутным запасом и пополняется непрерывно, а
отклонённый запрос токен не тратит. Корзины живут в памяти процесса, ключ -
`(subject, class)`, поэтому два токена не мешают друг другу.

| класс | маршруты | по умолчанию |
|---|---|---|
| `ask` | `POST /ask`, `POST /ask/stream` | 30/мин |
| `ingest` | `POST /ingest`, `POST /documents`, `POST /sources/scan`, изменения документов и заданий | 10/мин |
| `read` | `GET /documents`, `POST /search`, `/sessions`, `/jobs`, `/me` | 300/мин |
| `admin` | `/keys` | 20/мин |

`/healthz`, `/readyz`, `/info`, `/schema` и `/docs` не считаются. `POST /ask/stream`
тратит один токен при открытии потока, а не на каждое событие. Значение `0` выключает
класс; в режиме `off` (loopback) лимиты выключены по умолчанию, а явно переданные
`RateLimitSettings` работают и там. Переопределение - `OCRAG_RATE_LIMIT_ASK`,
`OCRAG_RATE_LIMIT_INGEST`, `OCRAG_RATE_LIMIT_READ`, `OCRAG_RATE_LIMIT_ADMIN` и
`OCRAG_RATE_LIMIT_MAX_BUCKETS`. Число бакетов ограничено, полностью пополнившиеся
корзины вычищаются, поэтому память не растёт вместе с числом когда-либо виденных
principal.

Превышение - `429` с `Retry-After` в секундах и обычным конвертом:
`{"error": {"code": "RateLimited", "message": "too many requests; retry later"}}`.
Тело не называет ни лимит, ни остаток корзины.

## Ошибки

Один конверт для всех отказов:

```json
{"error": {"code": "PermanentError", "message": "..."}}
```

| статус | причина |
|---|---|
| `400` | `ConfigError`, `ValidationError` (включая отсутствующую multipart-часть) |
| `401` | нет или неверный токен, `WWW-Authenticate: Bearer` |
| `403` | у токена нет scope |
| `404` | неизвестный документ, задание или сессия |
| `409` | задание уже завершено, отменять нечего |
| `413` | тело больше `request_max_body_size` |
| `422` | `PermanentError`, например неподдерживаемый формат загрузки |
| `429` | превышен лимит частоты; с `Retry-After` |
| `503` | `TransientError`, `DeadlineExceeded`; с `Retry-After` |

`X-Request-ID` возвращается в каждом ответе и повторяется в логах.
