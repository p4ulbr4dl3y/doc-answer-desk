---
id: s1-core-corpus-discovery
owner: session-1
scope:
  - packages/core/**
  - services/**
  - apps/cli/**
  - tests/e2e/**
  - docs/tasks/s1-core-corpus-discovery.md
  - docs/ARCHITECTURE.md
depends_on: [s1-cli-services-e2e]
status: doing
dod:
  - core-sources-use-case
  - services-ingest-corpus
  - cli-index-corpus
  - e2e-connector-corpus
  - make-check-green
---

# s1-core-corpus-discovery: обход корпуса как use case ядра

## Цель
Снять с приложений знание о том, где лежит корпус. `connector.discover()` уже есть в
порте и покрыт conformance, но публичного входа в него не было: CLI обходил пути сам, а
API пришлось бы делать то же самое третьим способом.

## Границы
- `packages/core/` получает `Pipeline.sources()` - единственный публичный вход в
  discovery. `Pipeline.part()` остаётся запрещённым (ARCH007).
- `services/` получает `PipelineService.ingest_corpus()`; `ingest_paths()` остаётся для
  разовых файлов, которых нет в корпусе.
- `apps/cli/`: `ocrrag index` без путей индексирует корпус коннектора.
- Формат `SourceRef`, порт `connector@1` и конфиги не меняются.

## Решения
- **Discovery - use case ядра, не приложения.** Только коннектор знает корень, шаблоны и
  принимаемые типы; ядро владеет бюджетом и нормализацией. Иначе каждый адаптер
  повторял бы обход по-своему.
- **Дедупликация и сортировка в ядре.** Коннектор вправе отдавать источники в любом
  порядке (и повторить uri после ретрая): `sources()` дедуплицирует по `uri` и сортирует,
  поэтому вывод CLI и порядок ingest детерминированы без доверия к плагину.
- **Discovery идёт через общий `_stage`.** Значит на него распространяются
  `stage_deadline_s` и retry на `TransientError`, как на любой вызов порта.
- **Пустой корпус - ошибка.** `ingest_corpus()` поднимает `ConfigError("connector found no
  sources")`, а не молча возвращает пустой список: `ocrrag index` без документов - это
  неверный конфиг, а не успех.
- **Явные пути не трогаем.** `ingest_paths()` по-прежнему читает файлы сам: он нужен для
  разового документа вне корпуса, и это не дублирование discovery.

## DoD
| DoD | Где |
|---|---|
| `core-sources-use-case` | `packages/core/src/ocrrag_core/pipeline.py`: `Pipeline.sources()` |
| `services-ingest-corpus` | `services/src/ocrrag_services/service.py`: `PipelineService.ingest_corpus()` |
| `cli-index-corpus` | `apps/cli/src/ocrrag_cli/cli.py`: `ocrrag index` без путей |
| `e2e-connector-corpus` | `tests/e2e/test_walking_skeleton.py`: корпус -> вопрос -> цитата |
| `make-check-green` | `make check`, `make e2e`, `make docs-check` |
