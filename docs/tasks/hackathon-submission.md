---
id: hackathon-submission
owner: arena
scope:
  - SECURITY.md
  - data/README.md
  - .agents/skills/rag-stack-colab/SKILL.md
  - packages/lib-layout/src/ocrrag_lib_layout/review.py
  - docs/tasks/hackathon-submission.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [kuz5-eval-and-demo, kuz6-citation-discipline, kuz7-clarify-junction]
status: review
dod:
  - submission-tree
  - docs-point-to-demo
  - lan-demo
---

# hackathon-submission: дерево «платформа плюс решение» и показ стенда по сети

Ветка `hackathon-submission` — то, что жюри открывает первым: платформа, решение
`kuznitsa` и доказательства, без чужих лабораторий, экспериментов и черновиков.
Эта карточка держит два вида правок, которые не принадлежат ни одной теме `kuz*`:

- следы чистки дерева — указатели в `SECURITY.md`, `data/README.md`, skill
  `rag-stack-colab` и комментарий `lib-layout` больше не ссылаются на удалённые отчёты;
- запуск стенда на `0.0.0.0` для проверяющего в той же сети: `demo.sh --host` включает
  штатный `OCRAG_AUTH=token`, печатает ключ и передаёт его сидеру корпуса.

## Что делаем

- Режем лаборатории, эксперименты, планы и отчёты, оставляя платформу, `labs/mlx_*`,
  `labs/hackathon-ii-kuznitsa`, контракты, ADR и карточки задач.
- Перенаправляем документацию на `make demo`, `DEMO.md` и `EVAL_REAL_MODEL.md`.
- Не обходим fail-closed: не-loopback bind разрешён только с токеном, а
  `OCRAG_TRUSTED_PROXIES` называет единственный прокси — Vite на loopback.

## DoD

- `make check` зелёный на очищенном дереве.
- `README.md` ведёт к демо, а не к удалённым отчётам.
- `demo.sh --host 0.0.0.0` печатает LAN-адрес и ключ; вход по ключу и `/quality`
  проверены с другого адреса.

## Верификация 2026-11-26

- `README.md` → `make demo` / `DEMO.md` / `EVAL_REAL_MODEL.md` — ведёт.
- `make check` — EXIT:0 на текущем дереве.
- `demo.sh --host 0.0.0.0` (порты 8010/5180, `--state-dir /tmp/kuz-lan-test`):
  баннер печатает `http://192.168.1.72:8010`, ключ, `Data 5 270 documents, 3 tickets`;
  без ключа `/v1/documents` → 401, с ключом → 200 (проверено через LAN-IP с этого же
  хоста); `/v1/quality-tickets` → 200, `/v1/ask` → `clarify`. Физическая проверка
  со второго ноутбука в сети жюри остаётся за командой на площадке.
- `submission-tree`: чистка дерева (снос лабораторий) не выполнялась — ветка
  `hackathon-submission` совпадает с `main`, доказательства (`eval_*.json`,
  диагностики, скрины) лежат рядом с решением. Снос накануне защиты признан более
  рискованным, чем лишний вес репозитория; если жюри требует тонкое дерево —
  вырезать всё, кроме `labs/hackathon-ii-kuznitsa`, `labs/mlx_*`, контрактов, ADR
  и карточек, плюс прогнать `make check`.
