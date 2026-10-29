# ocrrag-plugin-chunker-layout

Layout-чанкер (`ocrrag.chunker`: `layout`). Вход — `Document` с типизированными блоками,
выход — `Chunk[]`.

## Поведение

- Boilerplate выбрасывается по `type`: `drop_types` (по умолчанию `header`, `footer`,
  `page_number`). Пустые блоки игнорируются всегда.
- Блоки — атомарные единицы: текст блока никогда не режется, `Chunk.block_ids` всегда
  указывает на целые блоки. Поэтому overlap переносится целыми блоками-хвостами.
- `max_tokens`, `overlap`, `min_tokens` берутся из `ChunkOptions`.
- `min_tokens`: слишком короткий хвост приклеивается к предыдущему чанку (без дублей
  `block_ids`), отдельным чанком не отдаётся.
- Таблица (`type="table"`) никогда не режется: не влезает — начинается новый чанк, таблица
  остаётся целиком. Таблица также никогда не служит overlap-хвостом (не дублируется в индексе).
- `page_from`/`page_to` — по страницам блоков чанка; `text` — склейка текстов блоков через `\n`.
- `id = sha1("<document_id>:<order>")[:16]`, `order` = 0..n-1. Детерминизм: тот же вход и
  те же опции -> те же id.

## Токены

Точно, если задан существующий `tokenizer_path`:

```yaml
chunker:
  plugin: layout
  config:
    tokenizer_path: /path/to/tokenizer.json   # tokenizer.json эмбеддера (giga)
```

Иначе fallback: `ceil(len(text) / chars_per_token)`, `chars_per_token` по умолчанию `4.0`.

## Настройки

| key | default | смысл |
|---|---|---|
| `drop_types` | `["header","footer","page_number"]` | типы блоков, которые выбрасываются |
| `tokenizer_path` | `""` | `tokenizer.json` для точного подсчёта токенов |
| `chars_per_token` | `4.0` | fallback-оценка, если токенайзера нет |

## Известный зазор контракта

`BlockType` в `ports@1` не содержит `header`/`footer`/`page_number`. Если OCR-плагин отдаёт
эти метки, они либо мапятся в `other`, либо требуют `port@2`. Чанкер уже режет по `drop_types`,
тесты подают сырые метки через `Block.model_construct` — см. `docs/tasks/`.
