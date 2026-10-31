---
id: s1-web-verification-dock
owner: session-1
scope:
  - apps/web/src/components/VerificationDock.tsx
  - apps/web/src/components/CitationDialog.tsx
  - apps/web/src/components/Answer.tsx
  - apps/web/src/components/Chat.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/lib/citation.ts
  - apps/web/src/lib/search.ts
  - apps/web/e2e/verification-dock.spec.ts
  - apps/web/src/styles.css
  - docs/tasks/s1-web-verification-dock.md
depends_on: [s1-web-test-harness]
status: done
dod:
  - dock-tabs
  - no-body-lock
  - hover-preview
  - mobile-sheet
  - e2e-two-sources
---

# s1-web-verification-dock: док вместо модалки

## Зачем

`CitationDialog.tsx:48` вешает `overflow: hidden` на документ и закрывает чат: прочитать ответ и
сверить две цитаты одновременно нельзя, а возврат к вопросу стоит одного клика на каждую проверку.
Правая панель нужна ещё и как место для скана в фазе 2, поэтому её форма - часть контракта UI.

## Границы

- Входит: док с вкладками открытых источников, независимый скролл, превью цитаты при ховере,
  мобильный bottom-sheet, удаление модалки.
- Не входит: растр страницы и `bbox` (фаза 2), экспорт таблиц (отдельный таск), ресайз док-панели
  мышью.

## Решения

- **Док - часть раскладки, а не оверлей.** На `>= 1024px` это третья колонка, ниже - bottom-sheet;
  чат не теряет высоту, `overflow` на `body` не трогаем.
- **Превью цитаты не делает запрос.** Оно собирается из уже загруженного окна чанков
  (`GET /documents/{id}/chunks`), иначе ховер превращается в генератор запросов.
- **Вкладки живут в URL** (`?open=<id1>,<id2>&tab=<key>`), чтобы F5 и ссылка на проверку
  работали. Ключ вкладки - документ плюс окно страниц: один документ на двух страницах - это две
  вкладки, а повторное открытие той же цитаты не плодит третью.
- **Закрытие возвращает фокус на цитату.** Последняя закрытая вкладка запоминается, и фокус
  возвращается на кнопку источника с тем же ключом, а не теряется в конце страницы.
- **`Answer.tsx` передаёт `block_ids` дальше**, даже пока их некуда рисовать: фаза 2 не должна
  переписывать поток данных.

## DoD

| DoD | Где |
|---|---|
| `dock-tabs` | `VerificationDock.tsx`, `SessionScreen.tsx`, `?open=`/`?tab=` в `lib/search.ts` |
| `no-body-lock` | `CitationDialog.tsx` удалён, `styles.css` без `overflow: hidden` на `body` |
| `hover-preview` | карточка с названием, страницей и сниппетом в `Answer.tsx`, без запроса |
| `mobile-sheet` | bottom-sheet с ручкой: свайп вниз и Esc закрывают, фокус возвращается на цитату |
| `e2e-two-sources` | `apps/web/e2e/verification-dock.spec.ts`: две вкладки, обе читаемы, body не заблокирован |
