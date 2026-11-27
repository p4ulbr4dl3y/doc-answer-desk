# ocrrag-plugin-connector-files

Файловый коннектор (`ocrrag.connector`: `files`). Никакого парсинга: только перечисление
и чтение байтов.

## Поведение

- `discover()` — асинхронный генератор `SourceRef(uri=<root-relative posix path>,
  attrs={"size", "mtime"})`. Обход детерминированный: совпадения дедуплицируются и
  сортируются по `uri`. Скрытое (любая часть пути с `.`) и `.git` игнорируются.
- `patterns` — обычные glob-шаблоны `pathlib` (регистрозависимые); по умолчанию
  `**/*.pdf`, `**/*.png`, `**/*.jpg`, `**/*.jpeg`, `**/*.txt`, `**/*.md`.
  Верхний регистр расширения (`SCAN.JPG`) требует своего шаблона.
- `fetch(ref)` — читает байты, `media_type` по суффиксу (`application/pdf`, `image/png`,
  `image/jpeg`, `text/plain`), `content_hash = sha256`.
- Путь вне `root` (в том числе `..` и абсолютный) -> `ConfigError`: path traversal запрещён.
  Нет файла -> `PermanentError`. Неизвестный суффикс -> `UnsupportedFormat`.

## Настройки

| key | default | смысл |
|---|---|---|
| `root` | обязателен | корень обхода; не каталог -> `ConfigError` |
| `patterns` | `["**/*.pdf", "**/*.png", "**/*.jpg", "**/*.jpeg", "**/*.txt", "**/*.md"]` | glob-шаблоны |
