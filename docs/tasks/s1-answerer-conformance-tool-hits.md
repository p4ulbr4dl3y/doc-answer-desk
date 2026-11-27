---
id: s1-answerer-conformance-tool-hits
owner: session-1
scope:
  - packages/core/**
  - docs/contracts/ports@1.md
  - docs/tasks/s1-answerer-conformance-tool-hits.md
depends_on: [s1-core]
status: done
dod: [conformance-accepts-tool-hits, tool-citation-test, contract-prose-updated, make-check-green]
---

# s1-answerer-conformance-tool-hits: цитаты из агентского поиска

## Цель
Агентский answerer ищет через `deps["search"]` и может цитировать чанки, которых не было
в начальной выдаче. Сейчас `check_answerer` требует `cited ⊆ hits`, поэтому корректный
агентский плагин с цитатой из тула заваливает собственный conformance.

## Решение
`check_answerer` получает `seen_hits` - чанки, которые плагин нашёл через инъектированный
`SearchFn`. Сьют не может наблюдать этот фасад сам, поэтому тест плагина передаёт их явно.
Разрешённое множество = `hits ∪ seen_hits`; требование "не выдумывать чанки" сохраняется.

Заодно `docs/contracts/ports@1.md` перестаёт ссылаться на несуществующий
`AnswerOptions.budget`: бюджет лежит в `StageOptions.budget`, а ядро гарантирует
только wall-clock deadline вокруг `answer()`.

## Не входит
- сам плагин answerer (отдельный таск);
- изменение версии порта: сигнатура `answer()` не меняется, это расширение conformance.

## DoD
- `check_answerer(..., seen_hits=...)` пропускает цитаты из тул-поиска.
- Тест: без `seen_hits` та же цитата по-прежнему считается выдуманной.
- Проза контракта описывает цитаты из тула и реальное место бюджета.
- `make check` зелёный.
