---
id: web-guard-boundaries
owner: arena
scope:
  - scripts/web_boundary_check.py
  - tests/test_web_boundary_check.py
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/DocumentTable.tsx
  - apps/web/src/lib/popover.ts
  - apps/web/src/lib/snippet.ts
  - apps/web/src/lib/steps.ts
  - scripts/web_size_check.py
  - Makefile
  - .github/workflows/ci.yml
  - apps/web/src/lib/answer.ts
  - apps/web/src/lib/wire.ts
  - docs/DESIGN.md
  - docs/ARCHITECTURE.md
  - docs/adr/0060-web-layers-and-size-budget.md
  - docs/tasks/web-guard-boundaries.md
depends_on: [web-answer-normalized, web-wire-bounds]
status: done
dod:
  - semantic-boundary-is-a-gate
  - gate-red-on-a-mutation
  - gate-green-on-main
  - documented-in-design
  - ui-check
---

# web-guard-boundaries: семантическая граница проверяется машиной

## Зачем

Сегодня `apps/web` защищён машинно только в двух измерениях: **направление импортов**
(`eslint no-restricted-imports`, ADR-0060) и **размер файла** (`web_size_check.py`). Оба хороши —
и оба не заметили ни одной находки этого плана. Файл может быть коротким, импортировать
правильные слои и всё равно:

- разбирать `[chunk_id]` и `(обрезано)`;
- держать `<tr`-регэкспы;
- печатать `maxLength={300}` вместо сгенерированного предела;
- заново объявлять `MAX_PAGE_SIZE = 200`;
- гонять `for (… ) await api.…` по выбранным документам.

Всё это — одна и та же ошибка: **экран взял на себя знание сервера**. Пока правило живёт в
прозе, следующий экран повторит форму (ровно как это случилось с `lib/answers.ts` по ADR-0060).
Поэтому — фитнес-функция, как `arch_check.py` у бэкенда и `design_check.py` у интерфейса.

## Границы

- Входит: `scripts/web_boundary_check.py` с набором `WB01…WB08`, `make web-boundary` в
  `make ui-check`, запись в `docs/DESIGN.md` (§границы) и `docs/ARCHITECTURE.md` (строка в
  таблице гейтов), набор мутационных тестов.
- Не входит: вкусовые правила (длина имён, стиль), проверка React-хуков — этим заняты eslint.

## Правила

| Код | Правило | Ловит |
|---|---|---|
| WB01 | в `apps/web/src` нет разбора маркеров `[chunk_id]` | регулярка на `chunk[_ -]?id` внутри строк/шаблонов `lib/**` |
| WB02 | нет строки `обрезано` вне ветки совместимости (явный `// boundary-allow: WB02 ADR-0078`) | `обрезано` |
| WB03 | нет HTML-табличной разметки в `src` | `<tr`, `<td`, `<table` |
| WB04 | нет числовых `maxLength={N}` | `maxLength={[0-9]` |
| WB05 | в `lib/**` нет литералов пределов (200, 90, 300, 80, 50) вне `wire.ts` | список значений из `BOUNDS` |
| WB06 | нет пакетных циклов в `routes/**` и `hooks/**` | `for (`…`await api.` / `await *.mutateAsync(` внутри тела цикла |
| WB07 | в `lib/**` нет двух объявлений одной чистой функции (стемминг) | `function stem(` > 1 |
| WB08 | каждый файл `lib/**` либо используется, либо удалён | экспорт без импорта вне тестов |

Исключение оформляется так же, как в дизайн-гейте: `// boundary-allow: WB05 ADR-00NN` на самой
строке; метка без ADR — ошибка.

## Шаги

1. `scripts/web_boundary_check.py` по образцу `web_size_check.py` (baseline не нужен: гейт
   ставится на чистом `main` после фаз A–B, поэтому сразу нулевой допуск).
2. Мутационные тесты: для каждого кода — сниппет, который обязан покраснеть, и легальная форма,
   которая обязана промолчать (как `packages/core/tests/test_arch_rules.py`).
3. `Makefile`: `web-boundary` в `ui-check`; `.github/workflows/ci.yml` — в web-джобу.
4. `docs/DESIGN.md`: раздел «Границы» со ссылкой на этот таск и таблицу кодов.
5. `docs/ARCHITECTURE.md`: строка `web semantics | scripts/web_boundary_check.py WB01-WB08`.

## DoD

- Гейт краснеет на каждом из восьми искусственных нарушений и зелёный на `main`.
- `make ui-check` включает `web-boundary`; время прогона < 2 с.
- Правила задокументированы там, где их ищет ревьюер (`docs/DESIGN.md`, `docs/ARCHITECTURE.md`).
- `make docs-check` зелёный.


## Реализация и границы проверки

WB01–WB08 работают без baseline и проверяются мутациями. WB08 проверяет достижимость
производственных модулей `lib` по статическим, динамическим импортам и реэкспортам;
импорт только из теста и изолированный цикл не считаются использованием. Это проверка
модулей, не отдельных экспортов. Удалён неиспользуемый `lib/steps.ts`.

Существующая JSX-таблица документа — настоящая семантическая разметка, а не сырой HTML
из данных; она сохранена с адресными исключениями ADR-0067. Для JSX Prettier переносит
комментарий на непосредственно предыдущую строку — это единственное расширение правила
исключения на той же строке. Совместимость со старыми журналами отмечена ADR-0078,
пиксельные размеры поповера — ADR-0067. Лексический анализ не заменяет TypeScript AST
и не анализирует вложенные выражения в шаблонных строках; ограничения описаны в DESIGN.

Проверено: гейт ~0,5 с; 12 мутационных тестов, 702 Vitest, ESLint, TypeScript и Vite build
прошли. Полный `make ui-check` не подтверждён: в базовом дереве design сообщает R18,
web-size — превышение `client.ts`, Prettier — четыре прежних файла; штатный Python 3.12
в окружении недоступен. Проверка индекса задач прошла; `docs-check` дополнительно находит
пять существовавших конфликтов номеров ADR (0067–0071).
