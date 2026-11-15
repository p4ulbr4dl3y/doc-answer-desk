# ADR-0115: в проде остаётся один ответчик, остальное — labs

- Статус: accepted
- Дата: 2026-11-14
- Касается: `packages/plugin-answerer-agent`, `packages/plugin-ocr-hybrid`,
  `packages/plugin-ocr-unlimited`, `packages/plugin-ocr-paddle`, `packages/lib-pdf`,
  `packages/plugin-rerank-colbert-http`, `configs/pipeline`, `configs/experiments`, `labs`

## Контекст

Прод-пайплайн — `configs/pipeline/production.yaml` (его монтируют `docker-compose.yml` и
`compose.multi.yaml`): `connector -> ocr(hybrid) -> chunker(layout) -> embedder(giga) ->
store(pgvector) -> reranker(llamacpp) -> answerer(plain, escalate_to: rewrite) ->
answerer(rewrite)`. Всё, что не попадает в эту цепочку, в проде не исполняется — но
продолжает жить в воркспейсе: с тестами, conformance, arch-правилами, размерным
baseline и релиз-циклом.

Аудит мёртвого кода нашёл четыре класса:

1. **Порт без потребителя.** `contextualizer` (см. ADR-0114).
2. **Плагин без потребителя.** `plugin-rerank-colbert-http` — ни одна спека не
   выбирает `reranker: colbert-http`.
3. **Ветка плагина без потребителя.** Препроцессинг сканов (`preprocess_scans` в
   `ocr-hybrid`, весь `lib-pdf/preprocess.py`) и VLM-кэш
   (`plugin-ocr-unlimited`: `cache.py`, `cache_dsn`, `cache_table`, `forget_document`) —
   прод рендерит страницы сам и в кэш не ходит.
4. **Ответчик без потребителя в проде.** `plugin-answerer-agent` — движок
   closed-loop поиска, на котором стоит весь `labs/`-трек обучения сеарчера
   (`deep_v2_rows.py`, `deep_rollout_eval.py`, `deep_search_rft.py`,
   `searcher_stop_traces.py`, colab-харнесс).

Классы 1–3 удалены. Класс 4 удалять целиком было бы уничтожением исследовательского
трека, а не чисткой прода: трек — это ~40 файлов в `labs/`, которые импортируют
`ocrrag_plugin_answerer_agent`.

## Решение

- Классы 1–3: код удалён, истории достаточно (`git log --diff-filter=D`).
- Класс 4: `plugin-answerer-agent` **вынесен из воркспейса** в
  `labs/ocrrag_plugin_answerer_agent/` под прежним именем модуля. `labs/`-скрипты уже
  кладут свой каталог в `sys.path`, поэтому импорты не менялись.

Явные следствия выноса:

| Что | Было | Стало |
|---|---|---|
| Воркспейс | пакет `packages/plugin-answerer-agent` | нет (не в `uv.lock`, не в venv) |
| Entry point `ocrrag.answerer:agent` | есть | нет: `Registry.load()` отдаёт `plain`, `rewrite` |
| `make check` | тесты + conformance + arch | не видит пакет вообще |
| Прод-спеки | `agent.yaml` для сравнения режимов | `agent.yaml` остаётся примером в `configs/pipeline`, прод его не монтирует |
| Размерный baseline | строка `answerer.py: 832` | строки нет |

Тесты пакета удалены вместе с кодом, против которого писались: они проверяли `refusal` по
тексту и `select_hits` кортежем, а после ADR-0113 ни того, ни другого нет. Переезд их не
спас (импорт требует `PYTHONPATH=labs`, коллекция падает), а красные тесты в `labs/` создают
вид проверенного кода. История — в git (`git show <sha>:packages/plugin-answerer-agent/tests`).
Модуль оставлен только ради скриптов трека; сам он в гейт не входит.

## Последствия

- `make check` больше не подтверждает поведение сеарчера. Трек живёт как `labs/`: ломается
  — чинится по месту, регрессии ловятся прогонами на стенде, а не гейтом.
- Вернуть ответчик в прод — это новый пакет, entry point, conformance-прогон и ADR, а не
  «раскомментировать спеку». Так и задумано: у порта `answerer` в проде один
  исполнитель, и второй не появится случайно.
- `docs/SECURITY.md` F-12/F-14: митигации трейсов и защиты от инъекций остаются в
  `plugin-answerer-plain` (в проде) и в вынесенном коде (в labs), но гейт проверяет
  только прод-часть.
