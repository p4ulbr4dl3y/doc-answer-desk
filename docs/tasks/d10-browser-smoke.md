---
id: d10-browser-smoke
owner: arena
scope:
  - apps/web/src/**
  - apps/web/e2e/**
  - apps/web/playwright.config.ts
  - apps/web/vite.config.ts
  - docs/audits/2026-11-10-web-check.md
  - docs/tasks/d10-browser-smoke.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [d9-web-check-gates]
status: doing
dod:
  - failures-investigated-against-base-and-supported-chromium
  - make-ui-e2e-passes-with-supported-browser
  - browser-stub-limits-documented
---

# d10: проверить и исправить браузерные сценарии

На альтернативном headless Chromium 153 (не штатный для Playwright Chromium 156)
браузерный набор завершился с ошибками. Шесть проблемных сценариев также упали на
базовом `31a6f13`, причём один из них нестабилен. Подробности и условия — в
[отчёте](../audits/2026-11-10-web-check.md). Повторить на штатном Chromium и разобраться
в причинах, различая баги приложения, ожидания тестов и особенности окружения. Не
удалять проверки и не считать API-заглушки интеграционным стендом.

## Продолжение

В альтернативном Chromium 153 после исправлений прошли 46/46 сценариев; предыдущий
набор из 45 сценариев — дважды (90/90). Исправлены неполные SSE-данные, отсутствие
стадии в строке, асинхронное ожидание запроса и размер тестового диалога; добавлены
регрессии. Подробности и ограничения — в [сверке](../audits/2026-11-10-web-check.md).
Карточка остаётся `doing`: штатный Chromium 156 и `make ui-e2e` ещё не проверены,
реального backend в браузерном прогоне не было.

### Изоляция browser smoke

Добавлен общий fail-closed guard для запросов `/v1`, не перехваченных `page.route`,
и недостающие фикстуры. Отдельный барьер тестового Vite preview не даёт запросам,
попавшим в окно закрытия страницы, уходить в локальный API; обычный preview не меняется.
Повторный набор на альтернативном Chromium 153: 47/47. Штатный Playwright Chromium по-прежнему
отсутствует, поэтому критерий `make ui-e2e` остаётся открытым. Подробнее — в сверке.
