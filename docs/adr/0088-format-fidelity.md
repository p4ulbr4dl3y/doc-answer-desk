# ADR-0088: fidelity форматов — полнота извлечения и учёт потерь в `Document.attrs` без бампа `ocr@2`

- Статус: accepted
- Дата: 2026-11-11
- Касается: `ocr@2`, `ocrrag-lib-office`, `ocrrag-lib-pdf`, `ocrrag-lib-storage`, `ocrrag-plugin-ocr-hybrid`, `ocrrag-plugin-ocr-unlimited`, `ocrrag-plugin-ocr-paddle`, `ocrrag-plugin-connector-files`, `ocrrag-eval`, `ocrrag-services`, `apps/web`

## Контекст

Аудит обработки форматов на `05ecbd9` показал разрыв между растровым путём (`lib-pdf` +
`unlimited` с толерантным парсером по ADR-0011) и детерминированными парсерами
(`lib-office`) плюс цифровым PDF-слоем и фотографиями:

1. **Тихие потери в office/text.** `docx.py` читал только `body` и проверял английские
   подстроки `heading`/`list` в имени стиля — документы из русскоязычного Word теряли
   заголовки, списки, колонтитулы, сноски, URL ссылок, alt-текст иллюстраций и `rowspan`.
   `xlsx.py` открывал книгу только с `data_only=True` (формулы без кэша превращались в
   пустые строки), не разбирал `merged_cells`, приводил даты и числа через `str(val)` и
   включал скрытые листы. `text.py` разбирал Markdown построчными регулярными выражениями,
   из-за чего `# комментарий` внутри ограждённого блока кода превращался в заголовок
   `title`, а YAML frontmatter утекал в текст. TXT и CSV не читали UTF-16/UTF-32 и KOI8-R.
2. **Геометрия и предобработка растра.** `extract_page_text()` в `lib-pdf` возвращал сырые
   прямоугольники `pdfium` без сборки строк/колонок, дегифенации и фильтрации сквозных
   колонтитулов; зашифрованный PDF падал общим `OcrFailed`. `open_image()` не применял
   `ImageOps.exif_transpose`, поэтому фотографии с телефона уходили в OCR боком; для
   перекошенных и малоконтрастных сканов не было нормализации растра; усечённый ответ VLM
   (`finish_reason != "stop"`) падал сразу без повтора с увеличенным бюджетом токенов.
3. **Невидимость потерь и отсутствие метрик.** В отличие от `_Recovery` в
   `plugin-ocr-unlimited` (ADR-0011), экстракторы `lib-office` и цифровой PDF не считали
   отброшенные элементы, а `PROVENANCE_ATTRS` в `services.policy` не включал даже ключ
   `extractor`. В `packages/eval` не было харнесса CER/WER, F1 ячеек таблиц и проверки
   отсутствия тихих потерь по форматам.

## Решение

1. **Единый протокол полноты и потерь в `Document.attrs` (расширение ADR-0011).**
   Каждый экстрактор и OCR-движок записывает только ненулевые счётчики и фактические
   свойства разбора в `Document.attrs`:
   - провенанс: `extractor`, `encoding`, `delimiter`, `frontmatter_keys`, `code_blocks`,
     `formula_cells`, `formula_cached_missing`, `rotated_deg`, `deskewed`,
     `contrast_stretched`, `retried_truncated_pages`, `warnings`;
   - явные потери: `dropped_headers`, `dropped_footers`, `dropped_images`,
     `dropped_textboxes`, `dropped_comments`, `dropped_revisions`, `dropped_charts`,
     `dropped_hidden_sheets`, `dropped_hidden_rows`, `dropped_hidden_cols`,
     `dropped_html`, `dropped_annotations`, `dropped_scripts`.
   Все перечисленные ключи включаются в `PROVENANCE_ATTRS` (`services.policy` и
   сгенерированный `apps/web/src/lib/wire.ts` по ADR-0077), чтобы технические счётчики
   не засоряли пользовательские теги и фасеты корпуса (ADR-0065). Значения ограничиваются
   64 символами (`MAX_DOCUMENT_ATTR_CHARS`).
2. **Порт `ocr@2` не бампается.**
   - Блоки кода в Markdown и HTML сохраняются как `Block(type="text")` с ограждением
     ```` ```lang ... ``` ```` и счётчиком `code_blocks` в `Document.attrs`: чанкер уже
     режет длинные текстовые блоки по строкам, а веб-читатель распознаёт ограждённый блок
     кода и рендерит его моноширинным блоком без HTML-инъекций.
   - Внешние гиперссылки в DOCX, Markdown и HTML сериализуются в текст блока как
     `текст (url)` (когда `url` безопасен и отличается от текста), чтобы и ответчик, и
     читатель видели адрес без изменения схемы `Block`.
   - Иллюстрации с непустым alt-текстом (`descr`/`title`/`alt`) сохраняются как
     `Block(type="figure", text=alt)`, а без alt-текста учитываются в `dropped_images`.
     В веб-читателе (`apps/web/src/lib/document.ts`) пустой `figure` по-прежнему скрыт, а
     непустой отображается как подпись/примечание и открывается по цитате.
3. **Зависимости строго в `lib-office`, ядро чистое.**
   - Для CommonMark + GFM таблиц и YAML frontmatter в `ocrrag-lib-office` объявляются
     уже присутствующие в `uv.lock` пакеты `markdown-it-py>=3.0,<5` и `pyyaml>=6,<7`.
   - Детектор кодировок (`decode_text_bytes`: BOM UTF-8/16/32, UTF-16 без BOM по нулевым
     полубайтам, строгий UTF-8, различение CP1251 и KOI8-R по частотам строчных букв и
     русских биграмм, fallback Latin-1) пишется на стандартной библиотеке в `lib-office`.
   - Презентации `.pptx` и документы `.html`/`.htm` разбираются в `lib-office` через уже
     подключённый `defusedxml` и стандартный `html.parser` без новых внешних пакетов.
     Маршрут `/v1/documents/{id}/raw` по-прежнему отдаёт только растровые форматы и PDF
     (`X-Content-Type-Options: nosniff`), никогда не исполняя загруженный HTML в браузере.
4. **Растр и цифровой PDF.**
   - `open_image()` применяет `ImageOps.exif_transpose` после проверки бюджета пикселей.
   - GIF (`image/gif`) поддерживается покадрово наравне с многостраничным TIFF; для
     HEIC/HEIF, SVG, ODT/ODS/ODP, RTF, EPUB и DJVU `sniff_media_type` выдаёт явный
     `UnsupportedFormat` с именем формата.
   - `lib-pdf` получает детерминированную сборку цифровых страниц (строки, абзацы, XY-cut
     колонок, дегифенация, лигатуры, сквозные `header`/`footer`/`page_number`, типизированный
     `PdfEncryptedError(PermanentError)` и счётчик `dropped_annotations`) и опциональную
     предобработку растра сканов (ориентация 0/90/180/270, deskew, автоконтраст, адаптивный
     DPI), не меняющую по умолчанию побитовый паритет рендера страниц просмотра.
   - `plugin-ocr-unlimited` при усечении ответа (`finish_reason != "stop"`) делает один
     повтор с удвоенным бюджетом `max_tokens` и фиксирует `retried_truncated_pages`.
5. **Измеримость в `ocrrag-eval`.**
   - Подкоманда `python -m ocrrag_eval formats` считает CER, WER, F1 ячеек таблиц,
     точность типов блоков, IoU `bbox` и полноту учёта потерь на эталонном корпусе
     `data/golden/formats/`.

## Альтернативы

- **Бамп `ocr@3` ради `BlockType = "code"` и `Block.attrs`.** Отвергнуто: потребовало бы
  синхронной миграции всех OCR-плагинов, чанкера, канонического стора и схемы API без
  выигрыша для retrieval и UI.
- **LibreOffice в production-образе для рендера DOCX/XLSX/PPTX в PDF.** Отвергнуто:
  увеличивает образ на сотни мегабайт и расширяет поверхность атаки T5; канонические
  страницы `Page.blocks` и `DocumentTable` уже дают точный просмотр цитат в вебе.
- **Внешний `python-pptx` / `beautifulsoup4`.** Отвергнуто: OOXML-слайды и таблицы
  надёжно разбираются через `zipfile` + `defusedxml` с общей защитой `check_zip_bomb`,
  а HTML — через стандартный `html.parser`.

## Последствия

- Плюсы: ни один поддерживаемый формат больше не теряет данные молча; русскоязычные
  документы Word/Excel/1С/Notepad (RU-стили, формулы без кэша, UTF-16, CP1251, KOI8-R)
  и фото с EXIF-поворотом обрабатываются корректно из коробки; качество форматов проверяется
  автоматически через `ocrrag_eval formats`.
- Минусы: `PROVENANCE_ATTRS` расширяется — пользователь не сможет назвать собственный тег
  именем системного счётчика вроде `dropped_images` (это согласуется с ADR-0065).
