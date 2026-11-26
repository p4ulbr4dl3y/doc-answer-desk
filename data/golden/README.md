# Golden set `kuznitsa-v1`

`kuznitsa-v1.jsonl` — 56 сценариев хакатона «ИИкузница» по четырём действующим `.docx`-регламентам
ГК Софтлайн. Набор используется харнессом `scripts/eval_kuznitsa.py`, который прогоняет три
варианта пайплайна: `naive_rag`, `kuz1_only` и `kuznitsa_v2` (ответ, уточнение, эскалация,
замкнутый контур пополнения базы знаний и экспорт SFT-траекторий).

## Состав

| Категория | Строк | Что проверяет |
| --- | ---: | --- |
| `direct` | 24 | прямой ответ со ссылкой на нужный регламент |
| `clarify_2turn` | 14 | уточняющий вопрос на развилке и ответ после уточнения |
| `escalate_oot` | 11 | вопрос вне базы знаний: отказ и тикет в Службу качества |
| `escalate_loop` | 1 | исчерпание лимита уточнений: эскалация вместо ответа |
| `hitl_replenish` | 6 | ответ после публикации разъяснения специалистом |

## Схема строки

Все строки содержат `id`, `category` и `query` (вопрос на русском). Остальные поля зависят
от категории:

| Поле | Где | Смысл |
| --- | --- | --- |
| `expected_decision` | `direct`, `escalate_oot`, `escalate_loop` | ожидаемый вердикт: `answer` или `escalate` |
| `expected_doc_id` | `direct`, `clarify_2turn` | id целевого регламента |
| `must_contain_any` | `direct`, `clarify_2turn`, `hitl_replenish` | одно из ожидаемых слов в ответе |
| `expected_turn1`, `expected_turn2` | `clarify_2turn` | вердикты первого и второго ходов (`clarify` → `answer`) |
| `followup_user` | `clarify_2turn` | реплика пользователя, сужающая вопрос до одной дирекции |
| `followup_1`, `followup_2` | `escalate_loop` | два уточнения перед эскалацией |
| `regulation_document_id`, `regulation_title`, `section_ref`, `specialist_answer` | `hitl_replenish` | разъяснение, которое публикует специалист Службы качества |
| `reask_query` | `hitl_replenish` | повтор того же вопроса после публикации |

Пример строки `direct`:

```json
{
  "id": "dir-tech-01",
  "category": "direct",
  "query": "Кто проводит первичный скоринг возможной сделки на этапе пресейла в технических дирекциях?",
  "expected_decision": "answer",
  "expected_doc_id": "d0a84128c45ba50e",
  "must_contain_any": ["менеджер по продаже", "ss", "скоринг"]
}
```

## Как прогнать

```bash
uv run python scripts/eval_kuznitsa.py
```

По умолчанию харнесс берёт этот файл через `--golden`, запускает все три варианта на
детерминированном стабе и пишет отчёт `labs/hackathon-ii-kuznitsa/EVAL_REPORT.md` и
машиночитаемые метрики `labs/hackathon-ii-kuznitsa/eval_results.json`. Аргументы прогона:
`--llm-url` и `--llm-model` (живая модель), `--retrieval lab|prod`, `--variants`,
`--report-out`, `--json-out`, `--checkpoint` и `--resume` (переиспользование измеренных
сценариев после обрыва туннеля).

Прогон на живой `gemma-4-E2B-it` и его результаты описаны в
[EVAL_REAL_MODEL.md](../../labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md).

## `formats/`

`formats/` — синтетические файлы разных форматов и `manifest.json`: фикстуры для
`apps/api/tests/test_formats_raw.py` и `packages/eval`. Это тестовые данные, не корпус
хакатона; вопросы и разметка лежат в `kuznitsa-v1.jsonl`.
