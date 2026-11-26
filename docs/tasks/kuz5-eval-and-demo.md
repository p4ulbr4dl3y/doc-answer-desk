---
id: kuz5-eval-and-demo
owner: arena
scope:
  - labs/hackathon-ii-kuznitsa/**
  - data/golden/kuznitsa-v1.jsonl
  - scripts/eval_kuznitsa.py
  - packages/eval/src/ocrrag_eval/chat_cache.py
  - packages/eval/tests/test_chat_cache.py
  - labs/hackathon-ii-kuznitsa/app_factory.py
  - labs/hackathon-ii-kuznitsa/parity_app.py
  - scripts/demo_stand.py
  - docs/tasks/kuz5-eval-and-demo.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [kuz1-docx-structure, kuz2-dialog-answerer, kuz3-quality-loop, kuz4-web-quality-desk]
status: review
dod:
  - golden-set-kuznitsa-v1
  - ablation-eval-report
  - real-model-eval
  - self-contained-demo-stand
---

# kuz5-eval-and-demo: эталонный бенчмарк `kuznitsa-v1`, отчёт абляций и демонстрационный стенд

Проверочный набор по 4 регламентам Софтлайна (прямые факты/таблицы, двухходовая вариативность,
провокации вне регламентов и цикл живого пополнения БЗ), скрипт замера метрик и автономный
стенд демонстрации.

Отдельный артефакт `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md` — тот же бенчмарк на живой
`gemma-4-E2B-it` (Colab T4, пресет `rag-stack-gemma4`). Он показывает, что отчёт абляций снят на
детерминированном стабе, и разбирает реальные отказы (дисциплина маркеров `[chunk_id]`,
калибровка `clarify`, артефакт метрики OOT).
