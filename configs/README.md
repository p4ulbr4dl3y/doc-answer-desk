# Конфигурации

Pipeline spec — данные для сборки пайплайна, а не инструкция о том, какие модели уже
запущены. Проверьте плагины, зависимости, пути корпуса, endpoints и идентичность индекса
до применения спеки. Разные модели и конфигурации могут требовать переиндексации; см.
[архитектуру](../docs/ARCHITECTURE.md) и [CLI](../docs/CLI.md).

## `pipeline/`

| Файл | Назначение по описанию файла |
|---|---|
| `default.yaml` | базовый pipeline с dense-поиском и реранком |
| `paddle.yaml` | вариант базового pipeline с Paddle OCR |
| `hybrid.yaml` | вариант с гибридным OCR |
| `plain.yaml`, `production.yaml` | варианты ответчика для сравнения режимов |
| `mac-mlx.yaml` | локальный стенд Apple Silicon на Qwen3; см. [labs](../labs/README.md) |
| `production-colab.yaml` | развёрнутая прод-топология: Gemma/Giga/реранкер на Colab T4, Postgres + Paddle + Unlimited на Mac; DSN из `OCRAG_STORE_DSN` |
| `production.yaml.example` | шаблон оператора для Compose; нужно создать локальный `production.yaml` и настроить endpoints |

Комментарии в отдельных спеках могут фиксировать историю выбора на момент создания;
проверяйте их против кода и актуальных отчётов. Production-файл и секреты игнорируются
Git. Порядок bootstrap, параметры окружения и ограничения проверки — в
[инструкции по развёртыванию](../docs/multi-node.md), а не в одном только шаблоне.

## `experiments/`

Остались `smoke.yaml` для `make eval` и `replay-giga-plain-rewrite.yaml`. Имя файла с `prod`
само по себе не означает, что конфигурация проверена или подходит текущему развёртыванию.
