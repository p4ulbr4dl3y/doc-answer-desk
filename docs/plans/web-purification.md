# План: чистый веб — экран не пересчитывает то, что сервер знает

- Статус: proposed (план + 10 тасков `planned` в `docs/tasks/web-*`)
- Основание: ревизия `apps/web/src` (27k строк, 8,4k в `lib`) на `1c4688d`, сверенная с
  `services/`, `packages/core`, `packages/lib-*`, `apps/api` и `apps/cli`
- Заменяет: ничего. Дополняет `docs/plans/web-workspace.md` (это был план возможностей,
  этот — план чистоты) и опирается на ADR-0060 (слои), ADR-0065 (фильтры на сервере),
  ADR-0077 (словарь генерируется)
- ADR: нужен один — «нормализованный ответ» (ADR-0078). Остальное аддитивно по ADR-0035

## Зачем

Веерная проверка показала: **транспорт и слои чистые, домен — нет.** Один вход (`api/client.ts`),
типы из OpenAPI, авторизация решается `principal.require(...)` в `services`, фильтры корпуса
считает сервер, ранжирование поиска не пересчитывается — всё это держится и проверяется машиной
(`eslint` слои, `web_size_check.py`, `design_check.py`, `arch_check.py`).

Проблема в другом: **клиент восстанавливает то, что сервер уже знал и выбросил на границе API.**
`lib/answer.ts` (564 строки) почти целиком — разбор `[chunk_id]`, выковыривание `(обрезано)`,
поиск предложения-утверждения, перевод «чанк» → «фрагмент», обрезка хвостовых пачек ссылок.
Всё это сервер вычислил в `packages/lib-answer/citations.py` и тут же потерял: в `Citation` нет
`claim`, в `Answer` нет позиций маркеров. Рядом — второй класс находок: правила и пределы,
переписанные в `.ts` руками, уже разошедшиеся с Python (имя документа, TTL ключа).

Итог: фронт изолирован **архитектурно**, но не **семантически**. Этот план закрывает второе.

## Принцип: четыре закона

1. **Смысл рождается на сервере, слово — на клиенте.** Клиент вправе перевести `bm25` в
   «по словам» и `page_from` в «стр. 5». Клиент не вправе решать, какая ссылка настоящая,
   какое предложение утверждение и был ли ответ обрезан.
2. **Факт, который сервер знает точно, но отдаёт приблизительно, — дефект контракта, а не
   работа клиента.** Сервер сам выбрал окно сниппета (`core/snippet.py:159 match_window`) —
   значит он и должен сказать, попали ли слова запроса в окно, а не клиент регэкспом.
3. **Ни один лимит и ни один словарь не пишется в `.ts` руками.** Либо `schema.d.ts` (поле),
   либо `lib/wire.ts` (токен или число, сгенерированное из Python), либо его нет.
4. **Цикл запросов «по одному на элемент» — это отсутствующий endpoint.** Пятьдесят `PATCH`
   из браузера — не прогресс, а его имитация.

## Находки → дорожки

Severity: P0 — уже течёт или ломает e2e; P1 — стоимость в строках и в доверии; P2 — качество
контракта; P3 — гейт, чтобы не вернулось.

| ID | Sev | Что не так | Где | Таск |
|---|---|---|---|---|
| WEB-01 | P0 | e2e изображает конверт ошибки, которого API не отдаёт; значит **все** e2e-тесты ошибок идут по fallback-ветке | `apps/web/e2e/fixtures/api.ts:43` против `apps/web/src/lib/errors.ts:41` | `web-e2e-error-envelope` |
| WEB-02 | P0 | Лимиты и длины переписаны руками рядом со сгенерированным `BOUNDS`, который используется на одно поле | `apps/web/src/lib/search.ts:20-26`, `lib/access.ts:162`, `lib/ids.ts:3`, `maxLength={80,300,64}` | `web-wire-bounds` |
| WEB-03 | P0 | TTL ключа: форма предлагает 90 дней, серверный максимум настраивается и может быть меньше → 422 | `lib/access.ts:162` против `services/.../keys/model.py:36,207` | `web-wire-bounds` |
| WEB-04 | P0 | Три разных очерёдности имени документа (веб / сервер / CLI), причём комментарий на сервере утверждает, что она «та же, что у клиента» | `lib/format.ts:218`, `services/views.py:401`, `apps/cli/.../render.py:34` | `web-document-name-one-rule` |
| WEB-05 | P1 | `claim` (предложение-утверждение) сервер вычисляет и выбрасывает; клиент режет текст заново | `lib/answer.ts:519` против `lib-answer/citations.py:57,103` | `web-citation-claim` |
| WEB-06 | P1 | Имена и число страниц для каждой цитаты — отдельный запрос на документ (N+1) | `api/queries/documents.ts:98` | `web-citation-claim` |
| WEB-07 | P1 | Маркеры `[chunk_id]` и `(обрезано)` едут в тексте и чистятся в браузере, хотя `truncated` уже типизированный флаг | `lib/answer.ts:29,123,448` против `core/types.py:389` | `web-answer-normalized` |
| WEB-08 | P1 | Таблицы в чанках — HTML; браузер снимает `<tr>/<td>` тремя регэкспами | `lib/answer.ts:249,341`, `lib/document.ts:76` | `web-snippet-plain` |
| WEB-09 | P1 | Пакетные операции — циклы запросов из браузера, прогресс фиктивный, атомарности нет | `routes/CorpusScreen.tsx:228,250`, `hooks/uploads.ts:65` | `web-batch-operations` |
| WEB-10 | P2 | «Попало ли слово запроса в окно» и дедуп перекрытий считаются на клиенте; `matchKindLabel` написана и не используется | `lib/search.ts:248,277` | `web-search-match-on-server` |
| WEB-11 | P2 | Пара «живой ответ + журнал» дедуплицируется сравнением текста вопроса | `lib/session.ts:103` | `web-turn-identity` |
| WEB-12 | P2 | Два экземпляра `stem()` в самом фронте; `DECORATION` дублирует `BOILERPLATE` | `lib/document.ts:275`, `lib/evidence.ts:72`, `lib/document.ts:92` | `web-search-match-on-server` |
| WEB-13 | P3 | Ничто не мешает вернуть разбор маркеров обратно | нет | `web-guard-boundaries` |

## Дорожки

### Фаза A. Гейты и дешёвое удаление дублей (2–3 дня, контракт не трогаем)

| Таск | Результат | Контракт | ~файлов | DoD |
|---|---|---|---|---|
| `web-e2e-error-envelope` | Фикстура отдаёт `{"error":{"code","message"}}`; ошибки экранов проверяются настоящим кодом (`LayoutConflict`, `JobConflict`, `Forbidden`) | нет | 3 | `make ui-e2e`; тест: фикстурный 409 даёт ветку `LayoutConflict`, а не `HTTP409` |
| `web-wire-bounds` | Все числа и регулярки приходят из `lib/wire.ts`: `MAX_PAGE_SIZE`, `DEFAULT_SEARCH_K`, `MAX_SEARCH_K`, `MAX_SEARCH_CANDIDATES`, `MAX_TITLE_LENGTH`, `TITLE_CHARS`, `MAX_DOCUMENT_ATTR_CHARS`, `MAX_FILTER_DOCUMENTS`, `SESSION_ID_PATTERN`, `DEFAULT_KEY_TTL_DAYS`, `maxKeyTtlDays` | экспорт из Python в `scripts/export_wire_vocab.py` (не порт) | 8 | `make ui-check`; `grep` не находит литералов `200`/`90`/`80`/`300` в `lib/` и `maxLength={`; `tests/test_wire_vocab.py` расширен |
| `web-document-name-one-rule` | Одна очерёдность имени. Правило живёт в Python (`document_display_name`), веб получает `display_name` в `DocumentInfo`, `PagesResponse`, `Citation` | аддитивно, по ADR-0035 | 7 | тест: имя в строке корпуса, в сортировке `sort=title` и в цитате совпадает; CLI берёт ту же функцию |

**Почему первым.** Это то, что уже сломано: e2e не проверяет обработку ошибок, форма ключа
может получить 422 на штатном сценарии, а один документ называется по-разному на трёх экранах.

### Фаза B. Сервер отдаёт готовое (1–1,5 недели, аддитивный контракт + один ADR)

| Таск | Результат | Контракт | ~файлов | DoD |
|---|---|---|---|---|
| `web-citation-claim` | `Citation.claim` (предложение, ради которого пришла ссылка) и `Citation.document_title`/`page_count`; клиент удаляет `claimsOf` и N+1 за именами | аддитивно: три поля с дефолтами | 9 | `lib/answer.ts` минус ~60 строк; `core/conformance/answerer.py` проверяет `claim` ⊆ `text`; один запрос на диалог вместо `N` |
| `web-answer-normalized` | `Answer` отдаёт тело с готовой разметкой ссылок (позиции вставок или уже пронумерованный текст) и **не** клеит `TRUNCATION_MARKER` в `text` (`truncated` уже есть); `lib/answer.ts` перестаёт быть парсером | ADR-0078; аддитивно для порта, но семантика `text` меняется → conformance ответчика | 12 | `parseAnswer` заменён на `layoutAnswer(≤80 строк)`; негативный тест: ответ с мусорным `[deadbeef]` не печатает хеш; `(обрезано)` не встречается в `apps/web/src` |
| `web-snippet-plain` | `SearchHit.snippet` и блоки страницы приходят плейн-текстом; сырой HTML остаётся только там, где его правят и сохраняют обратно | аддитивно: `text_plain` рядом с `text` | 8 | `flattenMarkup` удалён; рендер таблицы в поиске и в доке совпадает с `parse_tables` по фикстуре |

**Ключевой риск и его цена.** `Answer.text` — не только экран: его читают CLI и eval, а маркеры
`[chunk_id]` — адресация для тех, кто читает лог. Поэтому таск не «убрать маркеры», а
«развести адресацию и печать»: `text` остаётся логом, рядом появляется то, что показывает экран.
Если ADR-0078 не согласуют — таск не начинается, а `web-citation-claim` всё равно закрывает
половину боли.

### Фаза C. Пакетные операции и идентичность (≈1 неделя)

| Таск | Результат | Контракт | ~файлов | DoD |
|---|---|---|---|---|
| `web-batch-operations` | `POST /documents/batch` (тег/снять тег/удалить) и один upload-job на несколько файлов; тот же журнал и прогресс, что у ingest | новые роуты + задание; порт не меняется | 10 | тег на 200 документов = 1 запрос и 1 задание; сбой посередине не оставляет половину без отчёта; e2e: 3 файла → одна задача |
| `web-search-match-on-server` | `SearchHit.matched` (и дедуп перекрытий) считает сервер — он выбирал окно; клиент рисует. `matchKindLabel` либо подключён, либо удалён | аддитивно: `matched: bool` | 6 | `splitHits` удалён; на фикстуре «слова вне окна» попадают в «ближайшее по смыслу» без участия браузера |
| `web-turn-identity` | Финальный SSE-кадр несёт `seq`/`message_id`; пара «живой ответ + журнал» дедуплицируется по id | аддитивно к событию `answer` | 5 | `withoutLivePair` не читает `text`; тест: правка заголовка вопроса не создаёт дубль на экране |

### Фаза D. Гейт, чтобы не вернулось (1–2 дня)

| Таск | Результат | ~файлов | DoD |
|---|---|---|---|
| `web-guard-boundaries` | `scripts/web_boundary_check.py` — фитнес-функция для семантической границы: запрещены `[chunk_id]`-разбор, `обрезано`, `<tr`, ручные `maxLength={<число>}`, литералы пределов в `lib/`, `for (… of …) { await api.` в `routes/`. Подключён в `make ui-check` | 4 | гейт краснеет на искусственном нарушении и зелёный на `main`; правило в `docs/DESIGN.md` §границы |

## Метрики (что считаем «чисто»)

| Метрика | Сейчас | Цель |
|---|---|---|
| `lib/answer.ts` | 564 строки, из них ~250 — разбор серверных маркеров | ≤180, ни одного `[chunk_id]` |
| Ручные копии серверных констант в `apps/web` | 6 (пределы, TTL, regex сессии, длины, `DECORATION`, `stem` ×2) | 0, дальше — гейт |
| Запросов на один экран диалога | `1 + N` (N = документы вне загруженной страницы корпуса) | 2 |
| Запросов на пакетную операцию | N | 1 |
| e2e-проверок, доходящих до типизированного кода ошибки | 0 (все через `HTTP<status>`) | все, что проверяют ошибку |
| Очерёдностей имени документа | 3 | 1 |

## Что сознательно **не** трогаем

- `lib/bbox.ts`, `lib/region.ts`, `lib/panes.ts`, `lib/split.ts`, `lib/scroll.ts`, `lib/toc.ts`,
  `lib/palette.ts`, `lib/rank.ts`, `lib/table.ts` — чистая презентация и геометрия экрана.
- `lib/evidence.ts` — подсветка пересечения «утверждение ↔ фрагмент»: это инструмент проверки
  на экране, серверу он не нужен (но сам `claim` обязан приходить с сервера, см. `web-citation-claim`).
- `lib/corrections.ts` и `expected_revision` — драфт редактора, сервер отказывает по ревизии.
- `MIN_REGION_FRACTION` — предпроверка, чтобы случайный клик не ждал модель; серверный минимум
  в пикселях остаётся главным.
- `can()`-гейты по scope — это UX, а не авторизация; проверки на сервере уже есть и не двигаются.
- `lib/format.ts` (плюрализация, байты, страницы) — язык, не политика.

## Порядок и зависимости

```
A: web-e2e-error-envelope ─┐
   web-wire-bounds ────────┤ (независимы, можно параллельно)
   web-document-name ──────┘
B: web-citation-claim ──> web-answer-normalized ──> web-snippet-plain
C: web-search-match ──┐
   web-turn-identity ─┤ (независимы)
   web-batch-ops ─────┘
D: web-guard-boundaries — после A и B (иначе гейт красный на собственном бэклоге)
```

Общие файлы (`lib/answer.ts`, `api/schema.d.ts`, `api/queries/documents.ts`) не делятся между
параллельными тасками: `web-answer-normalized` и `web-snippet-plain` идут строго по очереди.

## Конфликты по scope (важно перед стартом)

Часть целевых файлов уже занята активными тасками (`status: doing`). ARCH013 не пропустит
правку вне scope, поэтому каждый таск ниже либо ждёт закрытия чужого, либо расширяет его:

| Файл | Занят таском | Что делать |
|---|---|---|
| `apps/web/src/lib/wire.ts`, `lib/access.ts`, `lib/upload.ts` | `web-wire-vocab` (doing) | `web-wire-bounds` **продолжает** его, а не открывает второй на те же файлы |
| `apps/web/src/lib/session.ts`, `lib/token.ts`, `api/client.ts` | `sec2-token-lifecycle` (doing) | `web-turn-identity` ждёт `sec2` или входит в него |
| `services/.../journal.py`, `sessions.py` | `b1-session-pg` (doing) | `web-turn-identity` не трогает журнал, только кадр SSE |
| `packages/core/src/ocrrag_core/types.py` | `contract-store-document-stat`, `s1-answerer-escalation` | `web-citation-claim` и `web-answer-normalized` подаются как `contract-*`, а не правятся по месту |

## Оценка

| Фаза | Тасков | Дни (одна сессия) |
|---|---|---|
| A. Гейты и дубли | 3 | 2–3 |
| B. Сервер отдаёт готовое | 3 | 6–8 |
| C. Пакеты и идентичность | 3 | 5–6 |
| D. Гейт | 1 | 1–2 |
| **Итого** | **10** | **≈14–19 рабочих дней** |

Фаза A даёт 80% ощущения чистоты за 15% работы: она убирает уже случившийся дрейф и чинит
единственный гейт, который сейчас врёт (e2e ошибок).

## Приложение А: координаты находок

| Утверждение | Где проверено |
|---|---|
| `lib/answer.ts` = 564 строки; `parseAnswer` на 448, `tokenize` на 123, `dejargon` на 77, `trimTrailingCitations` на 436 | `wc -l`, `grep -n` |
| `Citation` (core) не несёт `claim`, хотя `citing_sentence` его вычисляет и отдаёт в `citation_snippet(claim=...)` | `packages/core/src/ocrrag_core/types.py:318`, `packages/lib-answer/src/ocrrag_lib_answer/citations.py:57,103` |
| `Answer.truncated` — типизированный флаг, и при этом `TRUNCATION_MARKER` клеится в `text` | `core/types.py:389`, `lib-answer/text.py:12`, `plugin-answerer-plain/answerer.py:329` |
| `Answer.text` сохраняет `[chunk_id]`; `strip_citation_markers` применяется только к отказу | `plugin-answerer-plain/answerer.py:323` |
| Маркеры и `(обрезано)` разбираются в браузере | `apps/web/src/lib/answer.ts:29,123,448` |
| Имена документов — по одному запросу на id | `apps/web/src/api/queries/documents.ts:98-106` |
| Пакетные операции — циклы `await` по выбранным | `apps/web/src/routes/CorpusScreen.tsx:228,250`, `apps/web/src/hooks/uploads.ts:65` |
| Пределы скопированы руками рядом с `BOUNDS` | `apps/web/src/lib/search.ts:20-26` против `apps/web/src/lib/wire.ts:184-203` |
| `BOUNDS` используется только для `maxUploadBytes` | `grep -rn "BOUNDS\." apps/web/src` → `lib/upload.ts:8` |
| TTL: клиент 90 дней, сервер — минимум из конфигурируемого максимума | `lib/access.ts:162` против `services/src/ocrrag_services/keys/model.py:36,179-214` |
| Три очерёдности имени документа | `lib/format.ts:218`, `services/src/ocrrag_services/views.py:401`, `apps/cli/src/ocrrag_cli/render.py:34` |
| `matchKindLabel` не используется | `grep -rn matchKindLabel apps/web/src` → только объявление |
| Дедуп перекрытий и «слова в окне» — на клиенте | `apps/web/src/lib/search.ts:277` |
| `withoutLivePair` сравнивает текст | `apps/web/src/lib/session.ts:103` |
| `stem()` дважды в одном фронте | `lib/document.ts:275`, `lib/evidence.ts:72` |
| `DECORATION` дублирует `BOILERPLATE` (+`figure` из чанкера) | `lib/document.ts:92`, `packages/lib-layout/src/ocrrag_lib_layout/review.py:59` |
| e2e-фикстура отдаёт чужой конверт | `apps/web/e2e/fixtures/api.ts:43-51` против `apps/web/src/lib/errors.ts:41-48` |
| `document_ids` ограничен 200 на сервере, на клиенте не проверяется | `services/src/ocrrag_services/policy.py:27` |
| Магические `maxLength` | `SessionHeader.tsx:85` (80), `Uploads.tsx:101`/`DocumentRow.tsx:132`/`DocumentHeader.tsx:100` (300), `corpus/SelectionBar.tsx:157,167` (64) |
| `isSessionId` не используется вне своего теста | `grep -rn isSessionId apps/web/src` |
| Клиент подставляет `k ?? 10` вместо того, чтобы опустить поле | `apps/web/src/api/client.ts:162` против `apps/api/src/ocrrag_api/schemas.py:137` |
