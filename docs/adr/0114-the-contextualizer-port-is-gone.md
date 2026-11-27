# ADR-0114: порт `contextualizer` удалён

- Статус: accepted
- Дата: 2026-11-14
- Касается: `packages/core` (`ports`, `pipeline`, `registry`, `errors`, `conformance`),
  `packages/plugin-contextualizer-llm`, `configs/pipeline`, `configs/experiments`, `docs/contracts`

## Контекст

`contextualizer` задумывался как стадия, которая дописывает к каждому чанку контекст
документа перед эмбеддингом (Anthropic-style contextual retrieval). Порт, плагин
`plugin-contextualizer-llm`, conformance, `FakeContextualizer` и ветка в пайплайне
существовали полностью — и при этом **ни одна спека не ставила эту стадию в цепочку**:
ни `configs/pipeline/production.yaml`, ни `mac-mlx.yaml`, ни `plain.yaml`, ни базовый
`default.yaml`. То есть код был живым по контракту и мёртвым по продукту.

Эксперимент, ради которого стадия писалась, закрыт:
[`docs/experiments/2026-10-30-contextual-retrieval.md`](../experiments/2026-10-30-contextual-retrieval.md)
(помечен «Устарело»), его спеки `replay-giga-dense-context.yaml` и
`replay-giga-dense-rerank-context.yaml` удалены вместе с портом.

Держать порт «на будущее» дороже, чем вернуть его: `ports.py` — контракт, который
обязан совпадать с `docs/contracts/ports@N.md`, у каждого порта свой conformance, свои
тесты в ядре и своя ветка в `Pipeline.run_ingest`. Мёртвая стадия в контракте — это
вопрос «а почему она не включена?» на каждом ревью.

## Решение

Порт `contextualizer` удалён из ядра целиком: `ports.py`, `pipeline.py`,
`pipeline_ingest.py`, `errors.ContextFailed`, `registry` (имя стадии), `conformance/`,
`FakeContextualizer`, тесты ядра. Плагин `packages/plugin-contextualizer-llm` удалён
вместе с пакетом.

Ingest-путь зафиксирован в **`docs/contracts/ports@11.md`**:

```
connector -> ocr -> chunker -> embedder -> store
```

Явное следствие: стадия `embedder` теперь требует `chunker` (раньше допускался вариант
`contextualizer -> embedder`), а `stage_kinds` в ядре больше не знает имени
`contextualizer`.

## Последствия

- Контракт ядра — версия 11. Спека, которая всё ещё пишет
  `{port: contextualizer}`, падает на валидации, а не тихо игнорируется.
- Оценка качества retrieval без контекстных чанков — это то, что prod и так делал;
  сравнение «с контекстом / без» осталось только в отчёте эксперимента.
- Возврат стадии — через новый порт (`port@12`) и новый ADR, не через восстановление
  файлов: у удалённой реализации не было ни одного потребителя, значит её интерфейс
  никем не проверен.
