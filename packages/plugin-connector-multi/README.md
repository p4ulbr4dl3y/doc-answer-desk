# ocrrag-plugin-connector-multi

Составной коннектор (`ocrrag.connector`: `multi`): несколько именованных коннекторов за
одной стадией `connector`. В пайплайне коннектор один (ADR-0089), поэтому «читать из
нескольких мест» решается адресацией: `uri = <имя точки>/<uri вложенного коннектора>`.

```yaml
stages:
  - port: connector
    plugin: multi
    config:
      mounts:
        - {name: contracts, plugin: files, config: {root: /data/contracts}}
        - {name: scans, plugin: files, config: {root: /mnt/scans, patterns: ["**/*.pdf"]}}
```

`ocrrag sources list` для такого конфига отдаёт `contracts/2024/a.pdf`, `scans/b.pdf`.

## Поведение

- Вложенный коннектор — любой плагин группы entry points `ocrrag.connector` с тем же
  `protocol_version` (`connector@2`). Его `config` проверяется его же `settings_model`;
  ошибка называет точку: `mount 'contracts': invalid plugin config`.
- `discover()` обходит точки в порядке конфига и добавляет префикс; `attrs` не меняются.
  Отказ одной точки роняет весь обход: частичный список показал бы её документы в
  `sources scan` как `missing`. Источник без `uri` -> `ConfigError`.
- `fetch(ref)` делит `uri` по первому `/` и отдаёт остаток точке; `RawDoc.uri` — полный.
  Точки с таким именем нет (или `uri` без остатка) -> `PermanentError`: это пропавший
  источник, а не ошибка конфига. Границу внутри точки (`..`, symlink) держит вложенный
  коннектор.
- `describe()` -> `ConnectorInfo(name="multi", location="contracts=/data/contracts; scans=/mnt/scans")`.
- `aclose()` закрывает все точки в обратном порядке; сбой одной не оставляет открытыми
  остальные. Неудачный `setup()` закрывает уже открытые.
- `plugin: multi` внутри `multi` -> `ConfigError`. Не тот порт или другая версия
  протокола -> `ProtocolMismatch`. Нет такого плагина -> `PluginNotFound`, не
  импортируется -> `PluginLoadError`.

## Имя точки

Имя — первый сегмент каждого `uri`, поэтому это один сегмент пути: буквы, цифры, `_`, `.`,
`-`, первый символ — буква, цифра или `_` (`.hidden`, `..`, `a/b` отклоняются). Имена
уникальны. Имя задаёт человек, а не путь: каталог можно перенести, `uri` не изменится.
Переименование точки меняет `uri` всех её документов.

## Переход с `files`

Коннектор не входит в отпечаток индекса, namespace остаётся прежним. `uri` получают
префикс, но `sources scan` сначала сравнивает байты: уже проиндексированный файл остаётся
`unchanged`, а не `added` + `missing`.

## Настройки

| key | default | смысл |
|---|---|---|
| `mounts` | обязателен, не пуст | список точек |
| `mounts[].name` | обязателен | префикс `uri`, уникальный |
| `mounts[].plugin` | обязателен | имя плагина-коннектора |
| `mounts[].config` | `{}` | настройки этого плагина |
