---
id: s1-web-design
owner: session-1
scope:
  - apps/web/**
  - docs/tasks/README.md
  - docs/tasks/s1-web-design.md
depends_on: [s1-web-shell, s1-ui-trust, s1-web-verification-dock]
status: done
dod:
  - design-tokens
  - paper-and-ink-palette
  - reading-surface
  - citation-as-marker
  - question-as-index-card
  - document-pages-as-sheets
  - corpus-and-search-screens
  - queue-and-upload-screens
  - mobile-native
  - contrast-aa
  - type-floor
  - no-anti-patterns
  - ui-check-green
  - ui-e2e-green
---

# s1-web-design: экран как читательский стол, а не дашборд

## Цель
Привести все экраны к одному осознанному визуальному языку. Продукт читают: вопрос,
ответ, страница документа. Поэтому основа - бумага и краска, а не карточки с тенями:
ответ лежит на листе, вопрос - тёмная каталожная карточка, цитата - маркер на тексте.
Ни один элемент не должен выглядеть как деталь универсального SaaS-кита.

## Границы
- `apps/web/src/styles.css`: токены (`@theme`), типографика длинного чтения
  (`.prose-text`, `.prose-doc`), маркер (`.marker`, `.marker-soft`), метки
  (`.rule-label`), табличные цифры (`.numeric`), лист страницы с метками обреза
  (`.page-sheet`), сброс анимаций при `prefers-reduced-motion`.
- `apps/web/src/components/ui.tsx`: Button, Card, Badge, EmptyState, ErrorNotice,
  Progress на новых токенах; выключенная основная кнопка - `bg-rule`, а не полупрозрачный
  чёрный.
- `apps/web/src/components/AppLayout.tsx`: каркас, навигация, вкладки, кнопка палитры,
  чип идущей обработки.
- Ответ и диалог: `Answer.tsx`, `Chat.tsx`, `LiveSteps.tsx`, `SessionHeader.tsx`,
  `VerificationDock.tsx`, `Composer.tsx`, `routes/SessionScreen.tsx`.
- Документ: `DocumentView.tsx`, `ScanPage.tsx`, `routes/DocumentScreen.tsx`.
- Остальные экраны: `routes/NewChatScreen.tsx`, `SearchScreen.tsx`, `CorpusScreen.tsx`,
  `QueueScreen.tsx`, `router.tsx`, а также `DocumentRow`, `DocumentPicker`,
  `RequestSettings`, `UploadCard`, `TokenScreen`, `CommandPalette`.
- `apps/web/index.html`: `viewport-fit=cover`, `theme-color`, `color-scheme: light`.
- Вне границ: API, контракты, состав экранов, тексты ошибок и права. Вёрстка не меняет
  поведение: те же запросы, те же состояния.

## Решения
- **Палитра холодная, не кремовая.** `paper #e9eae3`, `sheet #fbfcf7`, `ink #191a14`,
  `ink-soft #4e5047`, `ink-faint #66685b`, `rule #d6d8cc`, `rule-strong #b7baab`.
  Тёплый крем + сериф + терракота - самый узнаваемый сгенерированный набор; гроссбух
  холоднее и не спорит с маркером.
- **Один акцент.** Жёлтый маркер появляется только там, где текст действительно
  помечен: якорь цитаты в ответе, процитированный фрагмент, совпадение в поиске,
  активный фильтр, чип идущей обработки. Больше акцентов нет.
- **Линии вместо теней.** Иерархия задаётся волосяной линейкой (`rule`) и сменой
  поверхности; тени остались у двух поднятых поверхностей - поля вопроса и поповеров.
- **Серия для чтения, моно для координат.** Ответ, страница документа и фрагмент -
  серифным шрифтом с мерой ~68 символов; id, номера страниц, счётчики, время - моно с
  табличными цифрами. Метки разделов - малые капсы моно.
- **Ответ - страница, а не карточка.** Заголовок с линейкой, текст, затем источники
  строкой; фрагменты раскрываются по запросу. Если модель прислала только цитату без
  резюме, фрагмент показан сразу: складывать нечего.
- **Вопрос - каталожная карточка.** Тёмная плашка у правого края, как карточка,
  вложенная в книгу; ответ остаётся на бумаге, поэтому диалог читается сверху вниз без
  рамок.
- **Страница документа - лист с метками обреза.** Метки живут на `::before`, чтобы фон
  листа оставался плоским: контраст текста считается по одному значению, а метки не
  попадают под слово.
- **Мобильный - не уменьшенный десктоп.** Все поля 16 px на телефоне (iOS не зумит
  страницу), цели нажатия не меньше 44 px, подсветка тапа убрана, композер поднят над
  `safe-area`, вкладки внизу, панель источников - шторка с жестом.
- **Порог типографики.** Служебный текст не меньше 11 px, тело не меньше 12 px,
  основной текст - 13.5-17 px. `ink-faint` затемнён так, чтобы проходить WCAG AA 4.5:1
  на обеих поверхностях, а не только на светлой.

## DoD
| DoD | Где |
|---|---|
| `design-tokens` | `src/styles.css`: `@theme` с цветами, шрифтами, радиусами, тенями, кривыми |
| `paper-and-ink-palette` | `--color-paper/sheet/ink/rule/marker`, статусы приглушены |
| `reading-surface` | `.prose-text`, `.prose-doc`, мера `max-w-[68ch]` в `Answer.tsx` |
| `citation-as-marker` | `Answer.tsx`: якорь `.marker`, выноска с фрагментом без запроса |
| `question-as-index-card` | `Chat.tsx`: `bg-ink`, `w-fit`, серифный текст вопроса |
| `document-pages-as-sheets` | `.page-sheet::before` + `DocumentScreen.tsx`, `VerificationDock.tsx` |
| `corpus-and-search-screens` | `CorpusScreen.tsx`, `SearchScreen.tsx`, `DocumentRow.tsx` |
| `queue-and-upload-screens` | `QueueScreen.tsx`, `UploadCard.tsx` |
| `mobile-native` | `index.html`, `.page-sheet`, `after:-inset-2`, 44 px цели, 16 px поля |
| `contrast-aa` | `npx impeccable detect` на 7 маршрутах - 0 замечаний |
| `type-floor` | нет функционального текста ниже 11 px и тела ниже 12 px |
| `no-anti-patterns` | `impeccable detect` чист на `/`, `/search`, `/corpus`, `/queue`, `/chat`, `/corpus/<doc>`, `/settings` |
| `ui-check-green` | `npm run format/lint/typecheck/test/build`, 179 unit |
| `ui-e2e-green` | `npx playwright test`: 23 из 23 |

## Проверено вживую
Демо на телефоне по Wi-Fi: 4 русских markdown-документа, giga-эмбеддер, pgvector,
Qwen2.5-3B. Пройдены вопрос с цитатой, открытие страницы-источника, поиск, корпус,
загрузка, переименование и удаление диалога. Снимки 1440×900 и 390×844 просмотрены
глазами; горизонтальной прокрутки нет ни на одном экране.
