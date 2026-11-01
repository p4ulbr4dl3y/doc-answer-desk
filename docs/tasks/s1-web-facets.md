---
id: s1-web-facets
owner: session-1
scope:
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/src/lib/corpus.ts
  - apps/web/src/lib/corpus.test.ts
  - apps/web/src/components/DocumentRow.tsx
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/lib/search.ts
  - apps/web/e2e/corpus-facets.spec.ts
  - docs/tasks/s1-web-facets.md
depends_on: [s1-api-document-meta]
status: done
dod:
  - origin-filter
  - tag-filter
  - batch-select
  - batch-actions
  - inline-rename
  - e2e-tag-filter
---

# s1-web-facets: корпус как таблица, а не лента

## Зачем

`DocumentStat` теперь несёт `attrs`, `origin` уже был, а экран корпуса показывает плоский список.
Пользователю нужно сузить тысячу документов до десяти, собрать их в коллекцию и спросить по ним -
это одна задача, разрезанная на фильтр, выбор и действие.

## Границы

- Входит: фильтры по происхождению и тегам, множественный выбор, «спросить по выбранным», «назначить
  тег», «удалить», инлайн-переименование.
- Не входит: серверные агрегаты фасетов, сохранённые фильтры, `table_count`/`low_confidence` (нет
  данных), перетаскивание документов в коллекции.

## Решения

- **Фасеты считаются на клиенте.** `GET /documents` отдаёт все строки с `attrs`; до тысяч
  документов клиент справляется, а порт не получает метод без второй реализации.
- **Выбор - отдельно от фильтра.** Смена фильтра не сбрасывает отмеченное: иначе «выбрать из двух
  фильтров» невозможно; в URL живёт только фильтр.
- **Массовые действия идут существующими роутами.** «Спросить» - переход в `/chat?docs=…`,
  «назначить тег» - N последовательных `PATCH` с прогрессом, «удалить» - существующий `DELETE`.
- **Инлайн-переименование без модалки**, `Esc` отменяет, ошибка возвращает прежнее имя.

## DoD

| DoD | Где |
|---|---|
| `origin-filter` | фильтр `upload`/`connector`/`path` в `CorpusScreen.tsx` |
| `tag-filter` | чипы тегов из объединения `attrs`, несколько значений - «и» |
| `batch-select` | чекбоксы, «выбрать все на странице», счётчик |
| `batch-actions` | панель действий: спросить, тег, удалить (с подтверждением) |
| `inline-rename` | `DocumentRow.tsx`, `PATCH /documents/{id}` |
| `e2e-tag-filter` | Playwright: тег → фильтр → вопрос по тегу → только эти цитаты |
