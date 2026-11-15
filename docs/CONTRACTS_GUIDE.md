# Карта контрактов плагинов

Источники истины — `packages/core/src/ocrrag_core/ports.py` (включая `PORTS` и
`PROTOCOL_MAJOR`), `types.py` и conformance-тесты. Страницы ниже объясняют контракты;
при расхождении проверяйте код и тесты. Изменение версии контракта требует соблюдения
[правил разработки](CONVENTIONS.md) и соответствующего ADR.

## Текущие версии

| Порт | Версия | Пояснение |
|---|---|---|
| `connector`, `ocr`, `chunker`, `embedder`, `lexical`, `retriever`, `reranker`, `answerer` | `@2` | [ports@11](contracts/ports@11.md) заменяет `ports@2`: порт `contextualizer` удалён |
| `store` | `@10` | [store@10](contracts/ports@10.md) заменяет раздел store в более ранних страницах |

Не следует применять раздел store из старой страницы как действующую версию или
считать `@10` версией всех портов. Наличие нужного метода и конкретная семантика
проверяются по коду и тестам порта.

## Предыдущие версии

- [ports@1](contracts/ports@1.md) — ранний общий контракт.
- Версии store: [@2](contracts/ports@2.md), [@3](contracts/ports@3.md),
  [@4](contracts/ports@4.md), [@5](contracts/ports@5.md), [@6](contracts/ports@6.md),
  [@7](contracts/ports@7.md), [@8](contracts/ports@8.md), [@9](contracts/ports@9.md).
  Сохранены для истории изменений.
- Причины изменений — в [указателе ADR](ADR_INDEX.md); общая схема версионирования —
  [ADR-0035](adr/0035-contract-versions.md).

При добавлении или изменении контракта обновите эту карту и источники истины, а также
проверьте применимые conformance-тесты. Автоматическая проверка ссылок не проверяет
фактическую версию контракта.
