---
id: web-search-match-on-server
owner: arena
scope:
  - services/src/ocrrag_services/views.py
  - services/src/ocrrag_services/use_cases/retrieval.py
  - services/src/ocrrag_services/use_cases/ask.py
  - services/src/ocrrag_services/policy.py
  - services/tests/
  - apps/api/src/ocrrag_api/schemas.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/lib/search.ts
  - apps/web/src/lib/search.test.ts
  - apps/web/src/lib/document.ts
  - apps/web/src/lib/document.test.ts
  - apps/web/src/lib/evidence.ts
  - apps/web/src/lib/evidence.test.ts
  - apps/web/src/routes/SearchScreen.tsx
  - docs/tasks/web-search-match-on-server.md
depends_on: [web-snippet-plain]
status: planned
dod:
  - matched-computed-on-server
  - overlap-deduped-on-server
  - split-hits-deleted
  - one-stem-implementation
  - match-kind-used-or-deleted
  - ui-check
---

# web-search-match-on-server: «нашлось» решает сервер

## Зачем

`lib/search.ts:277 splitHits` делит выдачу на «точные» и «ближайшие по смыслу»:

- дедуп: ключ `document_id + первые 160 символов сниппета` — то есть перекрывающиеся окна
  одного документа схлопываются **эвристикой на подстроку**;
- «точность»: `matchCount(text, queryPattern(query)) > 0` — регэксп по словам запроса в окне.

Оба факта сервер знает точно. Окно выбирал он сам (`core/snippet.py:159 match_window`), и
именно он знает, нашлось ли слово: при отсутствии совпадения он **сознательно** отдаёт голову
чанка и называет это «ближайшее по смыслу» в своём же докстринге. Клиент это заново угадывает
по тексту, который сервер уже обрезал.

Показательная деталь: `matchKindLabel()` (`lib/search.ts:248`) написана и **не используется
нигде** — данные (`score_kind`) приходят, а экран их не показывает. Мёртвый код по конвенциям
запрещён; либо подключаем, либо удаляем.

Рядом — две копии `stem()` внутри самого фронта (`lib/document.ts:275`, `lib/evidence.ts:72`)
с одинаковыми порогами (7/5 символов), при том что серверный стемминг — 4 символа
(`core/snippet.py:STEM`): подсветка и «пересечение утверждения с фрагментом» режут слова по
разным правилам.

## Границы

- Входит: `SearchHit.matched: bool` и `SearchHit.dedup_key` (или серверный дедуп в
  `use_cases/retrieval.py`), удаление `splitHits`, один `stem()` в `lib/document.ts`, решение по
  `matchKindLabel`.
- Не входит: изменение алгоритма ранжирования, `k`, гибридный поиск.

## Шаги

1. `services/views.py`: `SearchHit.from_hit` получает `matched = _match_offset(...) is not None`
   (та же функция, что выбирала окно, — один источник правды) и `claim=""`.
2. `use_cases/retrieval.py`: дедуп перекрывающихся окон одного документа до `k` (сейчас клиент
   делает это после, поэтому `k` фактически меньше на экране).
3. `apps/api/schemas.py`: `matched: bool = True` (дефолт сохраняет поведение старых клиентов).
4. Веб: `splitHits` удаляется; `SearchScreen` группирует по `hit.matched`; `matchCount` остаётся
   только для подсветки в пределах окна (это презентация) либо тоже уезжает в `matched_ranges`.
5. `stem()`: одна реализация в `lib/document.ts`, `lib/evidence.ts` импортирует её; порог
   документируется рядом с серверным (`STEM = 4`) и совпадает с ним, если решим, что подсветка
   должна согласовываться с окном сервера.
6. `matchKindLabel`: подключить в строку результата (бейдж «по смыслу / уточнённый / по словам»)
   или удалить вместе с тестом.

## DoD

- `grep -rn "splitHits" apps/web/src` — пусто; `lib/search.ts` ≤ 210 строк.
- Фикстура «слова запроса вне окна» (сервер вернул голову чанка) даёт группу «ближайшее по
  смыслу» без участия браузера — тест на `SearchHit.from_hit`, не на компоненте.
- Одна функция `stem` в `apps/web/src/lib`; `evidence.test.ts` и `document.test.ts` зелёные.
- `make ui-check`, `make check` зелёные.
