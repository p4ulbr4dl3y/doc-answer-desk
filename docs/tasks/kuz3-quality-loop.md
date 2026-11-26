---
id: kuz3-quality-loop
owner: arena
scope:
  - services/src/ocrrag_services/**
  - services/tests/**
  - apps/api/src/ocrrag_api/**
  - apps/api/tests/**
  - scripts/export_wire_vocab.py
  - docs/SECURITY.md
  - docs/API.md
  - tests/security/**
  - docs/tasks/kuz3-quality-loop.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
depends_on: [kuz2-dialog-answerer]
status: review
dod:
  - auto-ticket-on-escalation
  - smtp-and-outbox-email-preview
  - expert-resolve-ingests-ruling-linked-to-regulation
  - sft-export-format
  - authz-negative-tests
---

# kuz3-quality-loop: заявки в Службу качества и живое пополнение базы знаний

При отказе/эскалации автоматически формируется запрос `№СК-…` с контекстом диалога и превью
отправляемого письма. При ответе ответственного специалиста Службы качества разъяснение
привязывается к выбранному регламенту и атомарно индексируется в корпус.
