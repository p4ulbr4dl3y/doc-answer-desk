---
id: s1-ocr-paddle-layout
owner: session-1
scope:
  - packages/plugin-ocr-paddle/**
  - configs/pipeline/paddle.yaml
  - labs/ocr_quality.py
  - docs/tasks/s1-ocr-paddle-layout.md
  - docs/tasks/README.md
  - docs/adr/0045-paddle-layout.md
  - docs/experiments/**
depends_on: [s1-ocr-paddle, s1-ocr-ru-bench]
status: doing
dod:
  - layout-regions-become-typed-blocks
  - page-ordered-is-true
  - tables-become-html-and-table-data
  - line-mode-remains-the-fallback
  - ocr-conformance-green
  - make-check-green
  - quality-and-speed-measured
---

# s1-ocr-paddle-layout: PP-DocLayoutV3 и таблицы поверх PP-OCRv6

## Цель
Сейчас paddle-плагин отдаёт одну строку - один `Block(type="text")`: на плотной странице
это 50-100 блоков без заголовков, колонтитулов и таблиц. Чанкер (`packages/plugin-chunker-layout`)
строит чанки по типам и порядку, поэтому построчный вывод ломает и `drop_types`, и
`respect_layout` (`configs/pipeline/paddle.yaml` вынужден держать `false`).

Нужен разметчик, который для русского документа даёт то же, что Unlimited-OCR, но на CPU:
регионы, порядок чтения, типы блоков и таблицы. Контракт `ocr@1` не меняется - меняются
только `Capabilities` (`layout=True`, `tables=True`) и содержимое `Page.blocks`.

## Что делаем
- **Layout.** `PP-DocLayoutV3` (Apache-2.0, 132 МБ, 25 классов, порядок чтения за один
  проход) через `paddleocr.LayoutDetection`. Модель даёт регионы и классы, но не текст:
  детектор строк прогоняется один раз по всей странице, и строка принадлежит региону,
  если её центр внутри его бокса. Кроп по региону терял всё, что модель не обвела
  (на форме ФНС - половину страницы, CER 0.471).
- **Порядок.** Блоки идут в порядке строк детектора, соседние строки одного региона
  склеиваются; `Page.ordered=True` сообщает чанкеру, что пересобирать порядок по
  геометрии не нужно. Порядок регионов модели семантически верен для колонок, но на
  формах и блоках подписей переставлял текст: на 10 страницах CER 0.099 -> 0.031.
- **Типы.** 25 классов сводятся к закрытому `BlockType`: `doc_title`/`paragraph_title` ->
  `title`, `text`/`content`/`abstract`/`reference*`/`vertical_text` -> `text`,
  `figure_title` -> `caption`, `header_image`/`image`/`chart`/`seal` -> `figure`,
  `number` -> `page_number`, `display_formula`/`inline_formula`/`formula_number` ->
  `formula`, `footnote`/`vision_footnote` -> `footnote`.
- **Абзац, не строка.** Подряд идущие строки одного региона склеиваются в один блок;
  смена региона начинает новый, иначе левая и правая колонки подписей перемешиваются.
  Перенос `кото-` / `рый` склеивается без дефиса, иначе в индексе появляется
  несуществующее слово. Строки не пересортируются: детектор уже отдаёт их сверху вниз и
  слева направо, а сортировка по `y` рвёт ряды цифровых ячеек.
- **Таблицы.** Табличный регион идёт в `TableRecognitionPipelineV2` (cell detection +
  SLANet), но с явно переданной кириллической rec: дефолт `PP-OCRv5_server_rec` русский
  не знает. Блок получает `type="table"` и `<table>`-разметку; `attach_tables` в ядре
  превращает её в `TableData`. Разметка принимается, только если содержит те же слова в
  том же порядке, что и прочитанные строки (допуск 2%): cell detection по кропу теряет
  строки страничного детектора, дублирует и переставляет ячейки, а структура не должна
  стоить текста. Страница прозы, которую модель приняла за таблицу, отсекается тем же
  правилом.
- **Отказы.** Нет layout-модели, пустой ответ модели, ошибка layout или таблицы - страница
  откатывается на построчный режим. Таблица без структуры или с неполной разметкой всё
  равно читается строками, а не выбрасывается.
- **Поток paddle.** Каждый backend (rec, layout, tables) живёт на своём выделенном потоке,
  включая загрузку модели: после layout-прогона второй документ в новом event loop падал с
  `paddle inference failed: std::exception`.
- **Фигуры и формулы.** Блок с геометрией и пустым текстом: чанкер использует такие блоки,
  чтобы не резать страницу через картинку, но в индекс они не попадают.

## Чего не делаем
- Не меняем `ocr@1` и `TableData`: таблица приходит HTML-ом, как у Unlimited, и парсится
  ядром один раз (ADR-0031).
- Не тянем `PP-StructureV3` целиком: он повторно делает layout и OCR, а его табличная rec
  по умолчанию не русская.
- Не берём `PaddleOCR-VL-1.6`: открытый issue PaddleOCR#18088 фиксирует деградацию
  кириллицы относительно 1.5. Эскалация через VL-1.5 - отдельный таск с порогом по
  confidence.
- Не включаем `medium` rec: на искажениях он хуже tiny (CER 0.148 против 0.088) и в 6 раз
  медленнее.

## DoD
- `check_ocr` зелёный на фейковых layout/table дублях; юнит-тесты на порядок строк
  детектора, разделение перемежающихся регионов, строку вне регионов, склейку переносов,
  цифровой ряд, таблицу, неполную разметку таблицы, низкий confidence и три отказа
  (layout, парсер таблицы, пустой layout).
- `configs/pipeline/paddle.yaml` проходит `test_configs` с `respect_layout: true` и
  `tables: true`.
- `make check` зелёный.
- Замер на `ru-ocr-benchmark-hard` и локальном golden set: 1-NED/CER и страницы в минуту
  до/после; цифры приложены в `docs/experiments/`.
