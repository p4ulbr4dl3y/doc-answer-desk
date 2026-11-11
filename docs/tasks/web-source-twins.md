---
id: web-source-twins
owner: arena
scope:
  - docs/tasks/web-source-twins.md
  - apps/web/src/lib/sources.ts
  - apps/web/src/lib/sources.test.ts
  - apps/web/src/components/SourcePicker.tsx
  - apps/web/src/components/SourcePicker.test.tsx
  - apps/web/src/components/SourceLine.tsx
depends_on: [s1-connector-multi]
status: review
dod:
  - twin-rows-print-their-address
  - missing-sentence-names-the-twin
  - ui-checks-green
---

# web-source-twins: два файла с одним именем в списке папки различимы

## Цель
С коннектором `multi` (ADR-0089) адрес источника — `<точка>/<путь>`, и `note.txt` из двух
точек встречается чаще, чем из двух подпапок. Список выбора печатал только имя, адрес жил
в `title`; предложение «в папке их больше нет» — тоже только имя, а за ним стоит удаление
без возврата.

## Что сделано
- `lib/sources.ts`: `sourceAddresses` — адрес под строкой только у близнецов (то же
  правило, что у выбора документа и описи: `collidingNames` + `elideUnderNames`);
  `sourceNames` — имя файла, а при совпадении имён весь адрес.
- `SourcePicker`: вторая строка — моно, `text-caption`, `ink-faint`, как у выбора
  документа; адрес входит в имя чекбокса.
- `SourceLine`: список отсутствующих называет близнецов по адресу.

## Вне scope
- Слово «папка» в текстах строки: при одном корне `files` оно точное, а клиент не
  ветвится по имени плагина. Смена слова — отдельное решение.
- Поля `connector` и `location` ответа `/v1/sources` по-прежнему не печатаются.

## DoD
`npm run test`, `lint`, `typecheck`, `format`, `make design`, `make web-size`,
`make web-boundary` зелёные.
