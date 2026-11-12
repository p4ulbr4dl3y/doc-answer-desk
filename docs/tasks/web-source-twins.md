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
status: done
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

## Проверено (2026-11-12, Python 3.11.2)

- `make ui-check` — зелёный целиком: сгенерированные `schema.d.ts`/`wire.ts` актуальны,
  `design`, `web-size`, `web-boundary`, `prettier`, `eslint`, `tsc`, `vitest`
  (865 тестов, 100 файлов), `vite build`. `make check` — зелёный.
- Оба правила держат тесты: `apps/web/src/lib/sources.test.ts:7-38` (адрес печатается
  только близнецам и только над показанными строками, общий префикс срезается) и
  `sources.test.ts:40-56` (`sourceNames` отдаёт имя, а при совпадении имён — весь адрес).
- Вызовы: `SourcePicker.tsx:73` (`sourceAddresses`), `Uploads.tsx` (тот же), предложение об
  отсутствующих — `SourceLine.tsx:288` (`sourceNames`), поэтому «в папке их больше нет»
  называет близнецов адресом.
- **Не проверено:** у `SourceLine` нет компонентного теста, так что формулировка
  предложения целиком не утверждается — только правило имён под ней; браузерный прогон
  (`make ui-e2e`) невозможен в этой среде (Chromium не скачивается).
