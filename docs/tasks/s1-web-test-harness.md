---
id: s1-web-test-harness
owner: session-1
scope:
  - apps/web/package.json
  - apps/web/package-lock.json
  - apps/web/vite.config.ts
  - apps/web/playwright.config.ts
  - apps/web/.prettierignore
  - apps/web/src/test/setup.ts
  - apps/web/src/components/Answer.test.tsx
  - apps/web/src/components/DocumentView.test.tsx
  - apps/web/e2e/**
  - .gitignore
  - Makefile
  - .github/workflows/ci.yml
  - docs/tasks/s1-web-test-harness.md
depends_on: [s1-web-transport-adr]
status: done
dod:
  - jsdom-rtl
  - component-tests-existing
  - playwright-smoke
  - make-ui-e2e
  - ci-web-e2e
---

# s1-web-test-harness: компонентные тесты и браузерный e2e

## Зачем

`vitest` работает в `environment: 'node'` (`apps/web/vite.config.ts:24`), поэтому компоненты не
проверяются вообще: тесты покрывают только `lib/`. Playwright не установлен, и браузерного
e2e-сьюта не существует. Фазы 2 и 3 добавляют canvas, стриминг и док с вкладками - если их писать без
тестов, регресс будет обнаруживаться глазами пользователя.

## Границы

- Входит: `jsdom`-окружение, RTL, тесты на два существующих компонента, Playwright-smoke,
  `make ui-e2e` и job в CI.
- Не входит: скриншотные тесты, визуальная регрессия, тесты на все экраны сразу.

## Решения

- **RTL на существующих компонентах, а не «сначала всё переписать».** `Answer.tsx` и
  `DocumentView.tsx` дают первый настоящий компонентный тест и фиксируют разметку ответа и
  документа до того, как док (фаза 1) и скан (фаза 2) её перестроят.
- **Глобальное окружение остаётся `node`.** Компонентный тест включает `jsdom` docblock-ом, а
  `src/test/setup.ts` подключает `@testing-library/jest-dom` и `cleanup` - без него vitest без
  `globals` не убирает DOM между тестами, и второй тест видит первый.
- **Playwright доказывает, что оболочка жива.** Пустой корпус, переходы `/` → `/corpus` →
  `/queue`, мобильный вид. Ответы API перехвачены фикстурами, наружу сеть не ходит; сценарии с
  OCR и реальным пайплайном остаются в `tests/e2e/*.py`.
- **Тест лежит рядом с компонентом** (`*.test.tsx`), как уже лежат тесты `lib/`.

## DoD

| DoD | Где |
|---|---|
| `jsdom-rtl` | `vite.config.ts`: `*.test.tsx` в `include`, `setupFiles`; docblock на компонентный тест |
| `component-tests-existing` | `Answer.test.tsx` (цитата кликабельна), `DocumentView.test.tsx` (таблица и подсветка) |
| `playwright-smoke` | `apps/web/e2e/smoke.spec.ts`, конфиг с `webServer` на `vite preview` |
| `make-ui-e2e` | `Makefile`: `ui-e2e` рядом с `ui-check` |
| `ci-web-e2e` | `.github/workflows/ci.yml`: шаг в job `web`, кэш браузеров |
