---
id: s1-plain-answerer
owner: session-1
scope:
  - packages/lib-answer/**
  - packages/plugin-answerer-plain/**
  - packages/plugin-answerer-agent/**
  - configs/pipeline/**
  - configs/experiments/**
  - docs/experiments/**
  - docs/tasks/s1-plain-answerer.md
  - pyproject.toml
  - uv.lock
depends_on: [s1-agent-answerer, s1-eval-answer-metrics]
status: doing
dod: [plain-answerer-plugin, answerer-conformance, plain-pipeline-config, plain-vs-agent-run, make-check-green]
---

# s1-plain-answerer: обычный ответчик одним проходом

## Цель
Второй режим из ADR-0004: retrieval один раз, ответ одним вызовом модели, без тулов.
Сейчас его нет - `plugin answerer: agent` всегда кладёт `tools` в запрос, поэтому
«выключить агентность» можно только костылями (`max_steps: 1` + `max_tool_calls: 0`),
которые стоят лишнего раунда и оставляют модель с недоступным инструментом.

## Решение
- Общий код выносится в `packages/lib-answer`: блок фрагмента, маркеры цитат, разбор
  `ОТКАЗ:`, обрезка по границе, сборка сообщений. Плагин не имеет права импортировать
  другой плагин (ARCH003), поэтому копипаста - единственная альтернатива lib.
- Новый плагин `packages/plugin-answerer-plain`, entry point `ocrrag.answerer = plain`.
  Порт `answerer@1` не меняется: `answer(query, hits, opts) -> Answer`.
- Плагин не запрашивает `deps["search"]` вовсе - в этом режиме повторного поиска нет по
  построению, а не по настройке.
- Агентский плагин переезжает на тот же lib без изменения поведения: цикл, бюджет и
  тул остаются на месте.
- Режим выбирается конфигом: `configs/pipeline/plain.yaml` против `agent.yaml` (ADR-0004).

## Конфиг
`configs/pipeline/plain.yaml` - тот же ingest и dense-поиск, что в `default.yaml`, плюс
стадия `answerer: plain`. `configs/experiments/replay-giga-plain.yaml` повторяет
`replay-giga-agent-window.yaml` во всём, кроме стадии ответчика, чтобы сравнение шло на
одних и тех же чанках.

Локальный `llama-server` для LFM3 запущен с `--reasoning on`. На промпте в 20k символов
модель тратит весь `max_tokens` на `reasoning_content` и возвращает пустой `content` с
`finish_reason: length` - то есть одним проходом не отвечает вообще. Поэтому во всех трёх
спеках ответчика стоит `extra_body: {chat_template_kwargs: {enable_thinking: false}}`:
llama.cpp b11969 читает этот флаг из шаблона, а не из `reasoning_effort`.

## Не входит
- второй порт или `strategy`-стадия: ADR-0004 прямо запрещает;
- мульти-запросный retrieval без тулов (query rewriting) - отдельный порт;
- смена ретривера, чанкера и реранкера.

## DoD
- `plain` проходит `check_answerer` на frozen-хитах.
- Тесты: цитаты только из показанных фрагментов, `ОТКАЗ:` без цитат, пустая выдача,
  обрезка контекста, repair после `finish_reason: length`, в теле запроса нет `tools`,
  плагин поднимается на `deps` без `search`.
- `configs/pipeline/plain.yaml` грузится и называет установленный плагин.
- Прогон plain против agent на dev-срезе: метрики ответа и время в
  `docs/experiments/`.
- `make check` зелёный.
