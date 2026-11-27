---
id: web-e2e-error-envelope
owner: arena
scope:
  - apps/web/e2e/fixtures/api.ts
  - apps/web/e2e/fixtures/errors.ts
  - apps/web/e2e/retry.spec.ts
  - apps/web/e2e/live-answer.spec.ts
  - apps/web/e2e/screens.spec.ts
  - apps/web/e2e/screens/catalogue.ts
  - apps/web/e2e/screens/scenes.json
  - apps/web/src/lib/errors.ts
  - apps/web/src/lib/errors.test.ts
  - docs/tasks/web-e2e-error-envelope.md
depends_on: []
status: review
dod:
  - fixture-emits-real-envelope
  - typed-code-reaches-the-screen
  - e2e-red-on-fallback-code
  - ui-e2e
---

# web-e2e-error-envelope: тесты ошибок проверяют настоящий код

## Зачем

Фикстура `e2e/fixtures/api.ts:43` отвечает Litestar-подобным конвертом
`{status_code, detail, extra:{code}}`, а клиент разбирает `{error:{code,message}}`
(`apps/web/src/lib/errors.ts:41`). Поэтому **каждый** e2e-тест, изображающий отказ, попадает в
fallback: код становится `HTTP<status>`, сообщение — generic. Ветки, на которых держится
поведение экранов, — `LayoutConflict` (409 при сохранении страницы), `JobConflict` (отмена
завершённой задачи), `Forbidden`, `SourceGone`, `ConfigError` — в браузере не проверяются
вообще. Гейт зелёный, поведение — нет.

## Границы

- Входит: конверт в фикстуре, один хелпер `refuse(status, code, message)`, перевод существующих
  `refuse(...)`-вызовов на коды из `routes/errors.py`, три сценария, где код меняет экран
  (конфликт ревизии, конфликт задачи, отсутствующая страница).
- Не входит: правки самих экранов, новые коды на сервере.

## Шаги

1. `e2e/fixtures/errors.ts`: `envelope(code, message)` + `refuse(status, code, message)`.
   Конверт — один, его форма берётся из `apps/api/src/ocrrag_api/routes/errors.py:82`.
2. `api.ts`: заменить локальный `refuse` на импорт; `routeNeedsToken` отдаёт
   `{error:{code:"Unauthenticated",message:...}}`.
3. Тест-страж в `lib/errors.test.ts`: фикстура и клиент согласованы — тело, собранное
   фикстурой, проходит `toApiError` в тот же `code`.
4. Сценарии: `retry.spec.ts` — 409 `JobConflict` не показывает «повторите»; `live-answer.spec.ts` —
   409 `LayoutConflict` оставляет редактор открытым с сообщением о чужой правке;
   `screens.spec.ts` — 403 `Forbidden` даёт текст «Ваш доступ не включает это действие».

## DoD

- `make ui-e2e` зелёный.
- Мутация: если фикстура вернёт `{status_code,...}`, тест «конверт согласован» краснеет.
- Ни один e2e не проверяет `HTTP4xx`/`HTTP5xx` как ожидаемый код.

## Результат

- `e2e/fixtures/errors.ts`: один конверт (`envelope(code, message, fields?)`), тип
  `ErrorCode` — имена из `routes/errors.py`, и `refuse(status, code, message)`. `api.ts`
  больше не держит своей формы отказа; все `fail`-ветки шлют `{error:{code,message}}`
  (`InternalError`, `ServiceUnavailable`, `Forbidden`), `routeNeedsToken` — `Unauthenticated`.
- **Найдено по дороге:** конверт расходился не только у фикстуры. Сервер кладёт `fields`
  списком `[{key, message}]` (`routes/errors.py`, `_model_validation_error`), а клиент читал
  их как словарь — форма получала `{[object Object]}` вместо причины. `readFields` теперь
  понимает список и словарь и склеивает два сообщения одного поля через `; `.
- Тест-страж (`lib/errors.test.ts`) читает **тот же** модуль, что и e2e: это он и покраснел
  на расхождении `fields`. Плюс проверка, что тело, собранное `refuse`, проходит
  `toApiError` в тот же `code`.
- Сценарии: `retry.spec.ts` — 409 `JobConflict` даёт «Действие уже неактуально», а не
  «Повтор уже запущен»; `live-answer.spec.ts` — 409 `LayoutConflict` оставляет редактор
  открытым с набранным текстом и предлагает «Перечитать страницу»; `screens.spec.ts` —
  новая сцена `error-access-1440` (403 `Forbidden` на списке корпуса) печатает
  «Ваш доступ не включает это действие.».
- Мутация проверена руками: если тело снова станет `{status_code, detail, extra}`, тест
  «keeps the code … on the way in» краснеет (`HTTP409`), и DoD выполнен.

## Проверено

- `apps/web`: `tsc --noEmit` чисто, `eslint .` чисто, `vitest run` — **729 passed**
  (79 файлов), `vite build` собирается.
- `make ui-e2e` в этой песочнице не запускается (Chromium не скачивается), поэтому три
  сценария не проверены браузером; их селекторы взяты из существующих тестов и разметки
  (`data-layout-conflict`, `aria-label="Текст блока 1"`, заголовок «Перечитать страницу»).
- `prettier --check` краснеет на двух **чужих** файлах (`components/Answer.tsx`,
  `QuestionIndex.test.tsx`): они не в скоупе и были такими уже на `1c4688d` — их формат
  правит таск `web-answer-normalized`, который эти файлы держит. `make ui-check` до них
  не дойдёт, пока они красные; это зафиксировано в PR.
