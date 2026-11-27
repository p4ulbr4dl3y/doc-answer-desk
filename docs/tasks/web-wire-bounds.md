---
id: web-wire-bounds
owner: arena
scope:
  - scripts/export_wire_vocab.py
  - tests/test_wire_vocab.py
  - services/src/ocrrag_services/__init__.py
  - services/src/ocrrag_services/policy.py
  - services/src/ocrrag_services/journal.py
  - services/src/ocrrag_services/keys/model.py
  - services/tests/test_keys.py
  - apps/web/src/lib/wire.ts
  - apps/web/src/lib/search.ts
  - apps/web/src/lib/search.test.ts
  - apps/web/src/lib/access.ts
  - apps/web/src/lib/access.test.ts
  - apps/web/src/lib/ids.ts
  - apps/web/src/lib/ids.test.ts
  - apps/web/src/router.tsx
  - apps/web/src/router.test.tsx
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries/documents.ts
  - apps/web/src/components/SessionHeader.tsx
  - apps/web/src/components/DocumentRow.tsx
  - apps/web/src/components/Uploads.tsx
  - apps/web/src/features/document/components/DocumentHeader.tsx
  - apps/web/src/routes/corpus/SelectionBar.tsx
  - apps/web/src/routes/AccessScreen.tsx
  - apps/web/src/routes/AccessScreen.test.tsx
  - apps/web/src/routes/CorpusScreen.tsx
  - docs/adr/0077-web-vocabulary-is-generated.md
  - docs/tasks/web-wire-bounds.md
depends_on: [web-wire-vocab]
status: done
dod:
  - bounds-generated-not-copied
  - session-id-pattern-generated
  - key-ttl-from-server
  - document-ids-bound-checked
  - no-numeric-literals-in-lib
  - ui-check
---

# web-wire-bounds: пределы и длины приходят из Python

## Зачем

ADR-0077 уже сгенерировал `lib/wire.ts` с `BOUNDS`, но **используется из него одно поле**
(`maxUploadBytes`, `lib/upload.ts:8`). Рядом, руками:

- `lib/search.ts:20-26` — `MAX_PAGE_SIZE`, `DEFAULT_SEARCH_K`, `MAX_SEARCH_K`,
  `MAX_SEARCH_CANDIDATES`, с комментарием «те же границы, что в API» — то есть копия;
- `lib/access.ts:162` — `EXPIRY_HORIZON_DAYS = 90` и `expiryFrom()` из него. Сервер считает
  срок как `min(DEFAULT_KEY_TTL_DAYS, max_key_ttl_days())`, а максимум — **переменная окружения**
  (`OCRAG_KEYS_MAX_TTL_DAYS`, `services/.../keys/model.py:179-214`). При развёртывании с
  `=30` форма создания ключа штатно шлёт 90 дней и получает `422 KeyInvalid`;
- `lib/ids.ts:3` — `SESSION_ID_PATTERN` переписан регуляркой и не используется вне своего теста;
- `maxLength={80}`, `{300}`, `{64}` в четырёх компонентах — `TITLE_CHARS`, `MAX_TITLE_LENGTH`,
  `MAX_DOCUMENT_ATTR_CHARS` из Python;
- `MAX_FILTER_DOCUMENTS = 200` (можно собрать больше чипов → 400) на клиенте не проверяется;
- `api/client.ts:162` подставляет `k: body.k ?? 10` вместо того, чтобы опустить поле и оставить
  дефолт серверу.

## Границы

- Входит: расширение `export_wire_vocab.py` (числа + строка-шаблон), `maxKeyTtlDays()` как
  runtime-значение из `/v1/info` **или** документированный отказ от него, реэкспорт из `wire.ts`,
  удаление литералов и магических `maxLength`.
- Не входит: изменение значений на сервере, новые scopes/токены.

## Решение по TTL (обязательно выбрать в PR)

1. `DEFAULT_KEY_TTL_DAYS` генерируется в `BOUNDS.defaultKeyTtlDays` — этого хватает, **если**
   максимум в конфиге не опускают ниже дефолта. Тогда `_effective_expiry` и клиент совпадают.
2. Максимум всё же настраивают → `PipelineInfo` получает `key_ttl_days: {default, max}`, форма
   строит пресеты из ответа и не предлагает недостижимое. Вариант 2 предпочтителен: он делает
   ограничение деплоя видимым, а не угадываемым.

## Шаги

1. `export_wire_vocab.py`: в `bounds` добавить `maxTitleLength` (`core.titles.MAX_TITLE_LENGTH`),
   `sessionTitleChars` (`services.journal.TITLE_CHARS`), `maxDocumentAttrChars`,
   `maxDocumentAttrs`, `maxFilterDocuments`; отдельным блоком — `SESSION_ID_PATTERN` как
   **строка**, чтобы `lib/ids.ts` компилировал `new RegExp(pattern)` и не мог разойтись.
2. `lib/search.ts`: удалить пять констант, реэкспортировать из `BOUNDS`
   (`export const MAX_PAGE_SIZE = BOUNDS.maxPageSize`). `MAX_SEARCH_K` и т.д. — так же.
3. `lib/access.ts`: `expiryFrom` берёт дни из `keyTtl` (вариант 2) с фолбэком на дефолт.
4. `api/client.ts`: `k: body.k ?? null` — поле опускается, дефолт остаётся серверным.
5. Компоненты: `maxLength={BOUNDS.maxTitleLength}` и т.д.
6. `isSessionId()` — либо использовать при разборе `/chat/:id` и ссылок, либо удалить вместе с
   тестом (мёртвый код конвенциями запрещён).
7. `Composer`/`useDocumentScope`: не давать выбрать больше `maxFilterDocuments` — кнопка гаснет
   с объяснением, как это уже сделано для «только по выбранным».

## DoD

- `make ui-check` и `make check` зелёные; `tests/test_wire_vocab.py` покрывает новые имена.
- `grep -rnE "\b(80|90|200|300)\b" apps/web/src/lib/{search,access,ids}.ts` — пусто.
- `grep -rn "maxLength={[0-9]" apps/web/src` — пусто.
- Мутация: `OCRAG_KEYS_MAX_TTL_DAYS=30` → форма ключа предлагает 30 и создание проходит.

## Результат

**Решение по TTL — вариант 2** (предел деплоя виден клиенту). `PipelineInfo` получил
`key_ttl: {default, max}`: `default = min(DEFAULT_KEY_TTL_DAYS, max_key_ttl_days())`,
`max = max_key_ttl_days()`. Форма ключа строит пресеты из `/v1/info`
(`expiryPresets` / `expiryFrom`), а до ответа берёт сгенерированные константы. На деплое
с `OCRAG_KEYS_MAX_TTL_DAYS=30` остаётся одна строка «30 дней», и создание проходит.

**Генератор** (`export_wire_vocab.py`) научился трём вещам, каждая нужна, чтобы не
оставить литерал:

1. `BOUNDS` пополнились `maxTitleLength`, `maxDocumentTitleChars`, `sessionTitleChars`,
   `maxDocumentAttrs`, `maxDocumentAttrChars`, `maxFilterDocuments`, `defaultKeyTtlDays`,
   `maxKeyTtlDays`.
2. `PATTERNS.sessionId` — `SESSION_ID_PATTERN` как **строка**; `lib/ids.ts` компилирует
   `new RegExp(...)`, так что правило в браузере и на сервере — одна строка.
3. Абсолютные re-export'ы (`from ocrrag_core import MAX_TITLE_LENGTH`) читаются **там, где
   значение написано** (`titles.py`), а не в `__init__`, который его переименовывает.
   Попутно: цикл-страж стал по-модульным (иначе `MAX_DOCUMENT_TITLE_CHARS =
   MAX_TITLE_LENGTH` выглядел как «`MAX_TITLE_LENGTH` импортирует себя»), и `Final`-аннотация
   без значения больше не считается определением имени.

**Клиент:** `lib/search.ts` реэкспортирует `BOUNDS`, `lib/access.ts` считает срок от `ttl`,
`api/client.ts` **опускает** `k` (дефолт остаётся серверным — для этого `SearchRequest.k`
стал `int | None`, а маршрут передаёт его только когда он есть), `usePageImage` берёт
`BOUNDS.defaultPageMaxSide`, `maxLength` в пяти компонентах — из `BOUNDS`, скоуп вопроса
гаснет на `maxFilterDocuments` и говорит почему.

`isSessionId` был мёртвым кодом: единственным его читателем был собственный тест. Шаг 6
карточки требовал выбрать — применить или удалить; он применён на границе URL: маршрут
`/chat/$sessionId` в `router.tsx` бросает `notFound()` до того, как экран существует, если
идентификатор не подходит под `PATTERNS.sessionId` (заодно `routeTree` экспортирован).
Следствие: букмарка на удалённый диалог, ссылка с пробелом или с идентификатором длиннее
128 символов даёт «Страница не найдена» и **не** ходит в API за сессией, которой никто не
создавал. Отвергать такие ссылки безопасно: тот же шаблон применяет сервер
(`session-jsonl/log.py:32`, `routes/feedback.py:22`), так что сессии с неподходящим
идентификатором не существует по построению. `router.test.tsx` держит это поведение:
без `beforeLoad` два теста падают, с ним — проходят.

## Проверено в песочнице (2026-11-12, Python 3.11.2)

- `make check` — зелёный целиком (ruff, `arch_check`, `size_check`, pyright, `pytest`
  unit+conformance, `docs_check`). Прошлая сверка не могла этого сделать: не было 3.12.
- `make ui-check` — зелёный целиком: `ui-types` пересобрал `schema.d.ts` и `lib/wire.ts`
  без расхождений (гейт «сгенерированное не устарело» пройден), `design`, `web-size`,
  `web-boundary`, `prettier`, `eslint`, `tsc`, `vitest` (865 тестов, 100 файлов), `vite build`.
- DoD-грепы пусты: литералов `80|90|200|300` в `lib/{search,access,ids}.ts` нет,
  `maxLength={N}` в `apps/web/src` нет; `export_wire_vocab.py --check` — файл актуален.
- Мутация TTL покрыта тестами, а не руками: `services/tests/test_keys.py:602,626-630`
  (`OCRAG_KEYS_MAX_TTL_DAYS=30` → `/v1/info` отдаёт `{default: 30, max: 30}`) и
  `apps/web/src/lib/access.test.ts:131` (пресеты строятся из ответа).
- **Не проверено:** `make ui-e2e` — Chromium не скачивается в этой среде (нет доступа к
  CDN Playwright, системного браузера нет). Браузерный прогон остаётся за `d10-browser-smoke`.

## Проверено

- `apps/web`: `tsc --noEmit`, `eslint .` — чисто; `vitest run` — **731 passed** (79 файлов);
  `vite build` собирается; `prettier --check` по изменённым файлам — чисто.
- Python (копия с `requires-python = ">=3.11"`; репозиторий остаётся на `>=3.12`):
  `tests/test_wire_vocab.py` — новые имена покрыты, включая путь через re-export и
  `PATTERNS`; `services/tests/test_keys.py` — новый тест `/info` с `=30`;
  `services/tests` и `apps/api/tests` — те же 7 предсуществующих падений, что и на HEAD,
  новых нет.
- DoD-грепы: литералов `80|90|200|300` в `lib/{search,access,ids}.ts` нет, `maxLength={N}`
  в `apps/web/src` нет; `export_wire_vocab.py --check` — файл актуален.
- `schema.d.ts` пересобран через `export_openapi.py` + `openapi-typescript` (в песочнице
  нет CPython 3.12, поэтому `make ui-types` не запускается; сверка сделана руками).
- **Не проверено:** `make check`, `make ui-check` целиком (нет 3.12) и `make ui-e2e`
  (Chromium не скачивается).
