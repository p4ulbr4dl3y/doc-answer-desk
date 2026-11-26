---
id: kuz6-citation-discipline
owner: arena
scope:
  - packages/lib-answer/**
  - packages/plugin-answerer-kuznitsa/**
  - scripts/eval_kuznitsa.py
  - labs/hackathon-ii-kuznitsa/**
  - docs/tasks/kuz6-citation-discipline.md
  - docs/tasks/kuz5-eval-and-demo.md
depends_on: [kuz5-eval-and-demo]
status: review
dod:
  - lenient-citations
  - schema-citations
  - citation-repair
  - clarify-calibration
  - oot-clarify-metric
  - real-model-eval
---

# kuz6-citation-discipline: вернуть реальной модели верные ответы, потерянные на маркерах

Прогон `kuznitsa-v1` на живой `gemma-4-E2B-it` (см. `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md`)
показал: retrieval не виноват (recall@5 = 24/24), но из 24 прямых ответов 8 ушли в
эскалацию с правильным текстом. Причина — формат ссылки, а не знание: модель писала
`[23.2]` (номер пункта), `[id1, id2]` (список в одной скобке), id документа вместо id
чанка или не ставила маркер вовсе, а `enforce_citations` режет ответ без резолвящейся
ссылки. Отдельно харнесс считал `clarify` на вопросах вне БЗ галлюцинацией.

## Что чиним

1. **Толерантный разбор ссылок** (`packages/lib-answer`) — новый слой
   `marker_groups` / `resolve_citations_lenient` / `canonicalize_citation_markers`.
   Строгий `resolve_citations` не меняется: он остаётся правилом «id или ничего» для
   остальных ответчиков. Толерантный слой включается только в `kuznitsa`:
   - скобка с несколькими токенами делится по `,`, `;`, пробелам;
   - номер пункта (`23.2`) маппится на наиболее релевантный чанк, у которого этот номер
     стоит началом строки (это факт из текста, а не похожесть);
   - id документа — на самый релевантный чанк этого документа из `seen`;
   - near-miss hash и `[1]` по-прежнему не резолвятся;
   - после резолва текст переписывается в канонические `[chunk_id]`, чтобы читатель
     открывал ссылку, а не номер пункта.
2. **Цитаты в схеме вердикта** (`answerer-kuznitsa`) — поле `citations: ["chunk_id"]`
   обязательно в JSON-схеме и разбирается из ответа; промпт просит именно id фрагментов.
3. **Один repair-вызов** — если `decision == "answer"` и ссылок нет, ответчик повторяет
   вердикт с требованием заполнить `citations`; выбирать можно только из показанных
   фрагментов, поэтому галлюцинация невозможна. Не помогло — прежняя эскалация
   `ungrounded_guard`.
4. **Калибровка `clarify`** — в промпте явный запрет переспрашивать, когда ответ уже
   однозначен в одном фрагменте, критерий развилки (два фрагмента дают разные правила) и
   два коротких примера.
5. **Метрика OOT** — `clarify` на вопросах вне БЗ считается отдельной корзиной
   `oot_clarify_rate`, а не галлюцинацией; `hallucination_rate` остаётся про ответы.

## DoD

- `lenient-citations`: unit-тесты на список в скобке, номер пункта, id документа, near-miss.
- `schema-citations`: вердикт без маркера в тексте, но с `citations`, принимается.
- `citation-repair`: второй короткий вызов восстанавливает ссылку; без него — эскалация.
- `clarify-calibration`: промпт запрещает лишний `clarify`, примеры в промпте.
- `oot-clarify-metric`: `oot_clarify_rate` в отчёте и JSON, `EVAL_REPORT.md` воспроизводится.
- `real-model-eval`: повторный прогон 56 сценариев на `gemma-4-E2B-it` (T4), таблица
  «до/после» в `EVAL_REAL_MODEL.md`.

## Результат на живой модели (T4, `gemma-4-E2B-it`)

| Метрика (`kuznitsa_v2`) | До | После |
| --- | ---: | ---: |
| `direct` с верной ссылкой (n=24) | 50.0% | **95.8%** |
| `doc_hit` (n=24) | 50.0% | **95.8%** |
| Эскалация `oot` с тикетом (n=12) | 83.3% | **91.7%** |
| Галлюцинации `oot` (n=12) | 16.7% | **8.3%** |
| HITL после публикации (n=6) | 66.7% | **100%** |
| `clarify` Ход 1 (n=14) | 21.4% | 21.4% |

Артефакты: `labs/hackathon-ii-kuznitsa/eval_results_gemma4_t4_after.json`,
`eval_direct_diagnostics_gemma4_t4_after.jsonl`. Прирост дало поле `citations` в схеме
вердикта: в диагностике все 24 вердикта пришли с ним, repair не понадобился ни разу.
Толерантный слой резолвил 4 ответа с номером пункта или списком в скобке.

Не закрыто: `clarify` на развилках (3/14) — промпт его не двигает; `esc-12-loop` после
лимита уточнений отвечает; `dir-ibproj-06` — содержательный промах модели.

