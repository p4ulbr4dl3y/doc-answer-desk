---
id: sec9-security-process
owner: arena
scope:
  - SECURITY.md
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/CONVENTIONS.md
  - AGENTS.md
  - scripts/docs_check.py
  - .github/workflows/ci.yml
  - .github/workflows/nightly.yml
  - tests/security/
  - docs/experiments/
  - docs/tasks/sec9-security-process.md
  - docs/tasks/README.md
depends_on: [sec0-hardening-zeros]
status: planned
dod:
  - disclosure-policy-published
  - negative-suite-in-ci-gate
  - fuzzing-nightly
  - threat-review-rule-in-conventions
  - register-linked-to-tasks
---

# sec9-security-process: раскрытие, негативный гейт, фаззинг, ревью угроз

## Зачем

F-18: без процесса закрытые находки открываются снова. Нужны три вещи: куда сообщать
(корневой `SECURITY.md` — написан вместе с этой документацией), что доказывает закрытие
(негативные тесты в гейте) и как не регрессировать (ревью угроз для новых фич, фаззинг
границ ввода).

Решение: `docs/adr/0074-security-hardening.md` §9.

## Границы

- Входит: негативный сьют `tests/security/` как часть обычной pytest-джобы (герметичный,
  без сети и docker, кроме `integration,postgres`); nightly-workflow с фаззингом
  (`hypothesis` на структуры в `lib-storage`/`lib-pdf`, `atheris`/libfuzzer по
  pdfium-обёртке локально); правило в `docs/CONVENTIONS.md` §5 и §7: PR, добавляющий
  публичный путь, scope, плагин или колонку с секретом, обновляет `docs/SECURITY.md`;
  проверка `scripts/docs_check.py`: каждая строка реестра F-xx ссылается на существующую
  таску, статус — из разрешённого набора (`open`, `partially`, `closing`, `closed`, `accepted`);
  процесс внешнего пентеста перед профилем B с отчётом в `docs/experiments/`.
- Не входит: bug bounty и юридические вопросы раскрытия (решает владелец), автоматическая
  проверка заголовков края в CI (это тест дорожки 1).

## Решения по ходу

- `docs_check` расширяется, а не заменяется новый скрипт: гейт документации уже есть в
  `make check` и в CI-джобе `check`.
- Фаззинг — nightly, не PR-гейт: находки становятся тасками, а PR-гейт остаётся быстрым
  (`docs/CONVENTIONS.md` §2: unit <10 s).
- Отчёт пентеста кладётся в `docs/experiments/` с датой, как другие измерения: это
  артефакт с временем жизни, а не нормативный документ.

## DoD

- `make docs-check` зелёный с новой проверкой реестра; `tests/security/` запускается в CI.
- Nightly-workflow существует и падает на найденном краш-кейсе (проверено синтетикой).
- `AGENTS.md` и `README.md` содержат по одной ссылке на `docs/SECURITY.md` (тонкий
  указатель, без деталей — `docs/CONVENTIONS.md` §5).
