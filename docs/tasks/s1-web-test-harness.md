---
id: s1-web-test-harness
owner: session-1
scope:
  - apps/web/package.json
  - apps/web/package-lock.json
  - apps/web/vite.config.ts
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/Answer.test.tsx
  - apps/web/src/components/CitationDialog.test.tsx
  - apps/web/src/lib/answer.test.ts
  - tests/e2e/web/**
  - Makefile
  - .github/workflows/ci.yml
  - docs/tasks/s1-web-test-harness.md
depends_on: [s1-web-transport-adr]
status: planned
dod:
  - jsdom-rtl
  - component-tests-existing
  - playwright-smoke
  - make-e2e-web
  - ci-web-e2e
---

# s1-web-test-harness: компонентные тесты и браузерный e2e

## Зачем

`vitest` работает в `environment: 'node'` (`apps/web/vite.config.ts:24`), поэтому компоненты не
проверяются вообще: тесты покрывают только `lib/`. Playwright не установлен, и `tests/e2e/web/`
не существует. Фазы 2 и 3 добавляют canvas, стриминг и док с вкладками - если их писать без
тестов, регресс будет обнаруживаться глазами пользователя.

## Границы

- Входит: `jsdom`-окружение, RTL, тесты на два существующих компонента, Playwright-smoke,
  `make ui-e2e` и job в CI.
- Не входит: скриншотные тесты, визуальная регрессия, тесты на все экраны сразу.

## Решения

- **RTL на существующих компонентах, а не «сначала всё переписать».** `Answer.tsx` и
  `CitationDialog.tsx` дают первый настоящий компонентный тест и фиксируют, что док (фаза 1)
  не ломает разметку ответа.
- **Playwright - один сценарий.** Загрузка → вопрос → открытие цитаты. Без сети наружу, на
  фейковом LLM из `tests/e2e`; цель - поймать «белый экран», а не проверить пиксели.
- **Тест лежит рядом с компонентом** (`*.test.tsx`), как уже лежат тесты `lib/`.

## DoD

| DoD | Где |
|---|---|
| `jsdom-rtl` | `apps/web/package.json`, `vite.config.ts`: `environment: 'jsdom'`, `@testing-library/react` |
| `component-tests-existing` | `Answer.test.tsx` (цитата кликабельна), `CitationDialog.test.tsx` (Esc закрывает) |
| `playwright-smoke` | `tests/e2e/web/smoke.spec.ts`, конфиг с `webServer` на `vite preview` |
| `make-e2e-web` | `Makefile`: `ui-e2e` рядом с `ui-check` |
| `ci-web-e2e` | `.github/workflows/ci.yml`: шаг в job `web`, кэш браузеров |
