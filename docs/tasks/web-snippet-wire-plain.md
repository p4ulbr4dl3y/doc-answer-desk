---
id: web-snippet-wire-plain
owner: session-core
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/pipeline_answer.py
  - packages/lib-answer/src/ocrrag_lib_answer/citations.py
  - packages/core/src/ocrrag_core/testing/__init__.py
  - services/src/ocrrag_services/naming.py
  - apps/web/src/components/VerificationDock.tsx
  - apps/web/src/components/VerificationDock.test.tsx
  - apps/web/src/api/schema.d.ts
  - packages/core/tests/test_table_row_window.py
  - packages/lib-answer/tests/test_citations.py
  - docs/API.md
  - docs/tasks/web-snippet-wire-plain.md
depends_on: [core-table-row-window]
status: review
dod:
  - citation-carries-plain
  - dock-prints-lines-not-a-paragraph
  - old-citations-still-render
  - targeted-gates-green
---

# web-snippet-wire-plain: цитата несёт тот же plain, что и поиск

## Зачем

D3 из аудита: **в окне цитаты строки таблицы склеены в абзац**. «· 0 |» уезжает в конец
чужой строки, и число-колонку восстановить нельзя.

Причина не в доке, а на проводе: `Citation` несёт только `snippet` — текст, который мог
прийти из записи, сделанной до того, как сервер научился отдавать plain (`SearchHit`
получил `snippet_plain` ещё в ADR-0031, цитата — нет). Док поэтому **всегда** идёт
`legacySnippet`: размечает `<td>`, потом сшивает строки, потому что у старой записи другой
структуры нет. Две строки таблицы превращаются в одну фразу.

## Решение

1. `Citation.snippet_plain: str = ""` — рядом с `snippet`. Оба поля аддитивны, дефолт
   пустой, `port@` не бампается (ADR-0035).
2. Заполняется там же, где режется окно, и тем же значением: `citation_snippet` уже режет
   из `plain_text`, поэтому `snippet_plain == snippet` у всего, что написано после этой
   карточки. Отдельная функция не нужна — нужен признак «эта запись знает plain».
3. Пустое `snippet_plain` = старая запись: клиент идёт `legacySnippet`, как раньше. Это не
   костыль, а то же правило, что у `SearchHit.snippet_plain`: поле либо есть, либо запись
   старше поля.
4. Док (`VerificationDock`) передаёт `snippet_plain` в `snippetText(snippet, plain)`.
   `snippetText` уже умеет оба пути; менять его не надо.

## Чего эта карточка не делает

- Не рисует сетку в доке: это `web-table-row-wire` (фаза 2).
- Не меняет `legacySnippet`: старые диалоги должны читаться так же, как читались.

## Что пришлось решить по ходу

- **Поле заполняется тем же значением, что `snippet`.** `citation_snippet` уже режет из
  `plain_text`, поэтому второй проход по разметке был бы вторым ответом на тот же вопрос.
  Пустое `snippet_plain` значит «запись старше поля», а не «plain совпал со snippet».
- **Схема сделала поле обязательным, и это правильно**: сервер сериализует его всегда, а
  «старого» клиента это не ломает — лишнее поле он игнорирует.
- **Три веб-фикстуры собирали `Citation` руками** и после перегенерации схемы перестали
  собираться. Это единственные новые ошибки `tsc`, которые дала карточка: 38 -> 41 -> 38.
- **`FakeAnswerer` в `core.testing` тоже заполняет поле.** Иначе тест API доказывал бы
  поведение тестового двойника, а не сервера: настоящие ответы плагинов идут через
  `lib_answer.citations.citation`, и он был исправлен первым.

## Тесты

- `lib-answer/tests/test_citations.py`: цитата несёт `snippet_plain`, равный `snippet`, и
  `table_row` того же окна.
- `VerificationDock.test.tsx`: цитата с `snippet_plain` печатает строки таблицы **тремя**
  строками (шапка, две записи), а не одной; цитата без поля (старая запись) печатает текст.
- `core/tests`: авто-цитата заполняет оба поля.

## DoD

- `snippet_plain` приходит в `citations[]` ответа `ask` и в записанных диалогах, созданных
  после изменения.
- Док печатает таблицу строками, метка `| ` и `·` на месте.
- Старая цитата без поля рисуется прежним путём (тест).
- `schema.d.ts` перегенерирован, провод аддитивен.
