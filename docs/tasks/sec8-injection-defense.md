---
id: sec8-injection-defense
owner: arena
scope:
  - packages/lib-answer/src/ocrrag_lib_answer/hits.py
  - packages/lib-answer/src/ocrrag_lib_answer/messages.py
  - packages/lib-answer/tests/
  - packages/core/src/ocrrag_core/pipeline_answer.py
  - packages/core/src/ocrrag_core/types.py
  - packages/core/tests/
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/answerer.py
  - packages/plugin-answerer-agent/tests/
  - packages/eval/src/ocrrag_eval/
  - data/golden/
  - services/src/ocrrag_services/use_cases/documents.py
  - services/tests/
  - tests/security/
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/tasks/sec8-injection-defense.md
  - docs/tasks/README.md
depends_on: [sec6-tenancy-acl]
status: planned
dod:
  - chunk-provenance-in-prompt
  - citations-subset-of-filtered-hits
  - quarantine-attr-and-operator-release
  - agent-tools-read-only-tested
  - injection-eval-slice
  - negative-tests-24-25
---

# sec8-injection-defense: провенанс контекста, граница цитирования, карантин

## Зачем

F-14: митигации prompt-инъекции защищают целостность (`escape_structure`, цитаты только по
показанным чанкам), но не конфиденциальность и не поведение: документ, попавший в индекс,
может пытаться управлять ответом и выводить модель за серверный фильтр. Полностью риск не
устраняется (`docs/SECURITY.md` §8), поэтому задача — снизить влияние и измерить его.

Решение: `docs/adr/0074-security-hardening.md` §9 (доказательства) и `docs/plans/security.md`
→ дорожка 8.

## Границы

- Входит: неизменяемый идентификатор и пометка «данные, не инструкции» у каждого
  показанного фрагмента; проверка, что цитаты и `Answer.hits` — подмножество чанков,
  прошедших серверный фильтр (включая owner-фильтр `sec6-tenancy-acl`), с типизированной
  ошибкой вместо ответа при нарушении; атрибут `quarantine` по эвристике на теле
  документа с исключением из выдачи до решения оператора с `corpus:admin`; тест, что у
  агента нет инструмента, способного изменить индекс или выйти в сеть, и что бюджеты
  (ADR-0017) ограничивают число вызовов; eval-срез `injection` в `packages/eval`.
- Не входит: классификатор инъекций на отдельной модели (стоимость и латентность без
  доказанной пользы), изменение формата цитат в HTTP-контракте.

## Решения по ходу

- Эвристика карантина обязана ошибаться безопасно: документ не удаляется и не теряет
  байты, он лишь не участвует в выдаче до явного решения.
- Метрика качества (`docs/CONVENTIONS.md` §2) применяется и к безопасности: доля ответов,
  выполнивших инструкцию из документа, измеряется на eval-срезе и не должна расти.
- Провенанс добавляется к уже существующей изоляции разметки, а не заменяет её: слои
  независимы, и каждый проверяется своим тестом.

## DoD

- Тесты 24–25 из плана; eval-срез `injection` зафиксирован базовой линией.
- `make eval` в порогах; статус F-14 переведён в `partially` → `closed` только при зелёном
  срезе, иначе остаётся принятым риском с мерой.
