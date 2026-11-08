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
  - services/tests/test_policy.py
  - apps/web/src/lib/wire.ts
  - apps/web/src/lib/search.ts
  - apps/web/src/lib/search.test.ts
  - apps/web/src/lib/access.ts
  - apps/web/src/lib/access.test.ts
  - apps/web/src/lib/ids.ts
  - apps/web/src/lib/ids.test.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries/documents.ts
  - apps/web/src/components/SessionHeader.tsx
  - apps/web/src/components/DocumentRow.tsx
  - apps/web/src/components/Uploads.tsx
  - apps/web/src/features/document/components/DocumentHeader.tsx
  - apps/web/src/routes/corpus/SelectionBar.tsx
  - apps/web/src/routes/AccessScreen.tsx
  - apps/web/src/routes/CorpusScreen.tsx
  - docs/adr/0077-web-vocabulary-is-generated.md
  - docs/tasks/web-wire-bounds.md
depends_on: [web-wire-vocab]
status: planned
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
