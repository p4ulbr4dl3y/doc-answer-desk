---
id: s1-model-baseline
owner: session-1
scope:
  - configs/pipeline/**
  - docs/adr/0005-model-baseline.md
  - packages/core/tests/test_configs.py
  - docs/tasks/s1-model-baseline.md
depends_on: [s1-core, s1-embed-giga, s1-rerank-llamacpp]
status: done
dod: [adr0005-accepted, config-names-installed-plugins, config-test-green, make-check-green]
---

# s1-model-baseline: ADR-0005 accepted и честный default.yaml

## Цель
ADR-0005 перестаёт быть предложением и фиксирует реальный стек, а `configs/pipeline/default.yaml`
называет те плагины, которые существуют в `packages/`, а не те, что планировались год назад.

## Что было сломано
- `default.yaml` остался в формате спеки v1 (`connector:`/`ocr:` верхним уровнем). Ядро уже
  живёт на v2 (`stages: [{port, plugin, config}]`), то есть файл не проходил `load_spec` вообще.
- Имена плагинов разошлись с кодом: `bge-m3` вместо `giga`, `bge-reranker` (плагина не было)
  вместо `llamacpp`, `docling` (плагина нет) вместо `unlimited`, `fs` вместо `files`.
- Ничего это не ловило: конфиг не грузился ни одним тестом, поэтому гнил молча.

## Решения
- ADR-0005: `status: accepted`. Реранкер — `ru-reranker-edge-150m` Q8_0 (149M, Apache-2.0),
  потому что 0.005 nDCG@10 разницы с bge-m3 меньше шума eval-набора, а 568M против 149M —
  постоянная. Обратный переход остаётся правкой `plugin`/`model` в конфиге.
- `default.yaml` — стадии `files`, `unlimited`, `layout`, `giga`, `pgvector`, `llamacpp`,
  опции из референсного прогона. Стадии `answerer` нет: плагина нет, и конфиг не должен
  изображать работающий ответчик. Строка про ответчик остаётся открытым вопросом ADR.
- `packages/core/tests/test_configs.py` — страж: каждый `configs/pipeline/*.yaml` грузится
  `load_spec`, покрывает ингест, и каждое имя плагина есть среди установленных entry points
  группы `ocrrag.<port>`. Плагины не импортируются, чтобы не нарушать ARCH001.

## Не входит
- плагин ответчика и строка `answerer` в конфиге;
- прогон eval на золотом наборе: числа nDCG@10 взяты из карточки модели и локального
  паритетного бенча (Q8_0 против fp32), а не из `packages/eval`. Пока этого прогона нет,
  ADR опирается на внешнюю метрику — это первое, что стоит закрыть.
- латентность как отчётная величина: замеры сняты на загруженном общем хосте.

## Итог

Закрыто 2026-11-12 по DoD. Две поправки к тексту выше: вопрос об ответчике закрыт ADR-0058
(`plain.yaml`, `agent.yaml`), а golden-прогон на `ru-reranker-edge-150m` есть
(`docs/experiments/2026-10-30-golden-retrieval.md`). Head-to-head с `bge-m3` не делался —
это не входило в DoD.
