---
id: s1-api-document-meta
owner: session-1
scope:
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - packages/core/src/ocrrag_core/pipeline.py
  - services/src/ocrrag_services/__init__.py
  - services/src/ocrrag_services/service.py
  - docs/tasks/s1-api-document-meta.md
depends_on: [contract-store-meta-v7]
status: done
dod:
  - patch-route
  - attrs-in-list
  - validation
  - tests
---

# s1-api-document-meta: правка названия и тегов по HTTP

## Зачем

`store@7` умеет менять метаданные, но HTTP-поверхность всё ещё только читает. Корпус без
переименования и тегов - это список хешей с именами файлов.

## Границы

- Входит: `PATCH /documents/{id}`, `attrs` в `GET /documents`, валидация тегов.
- Не входит: массовый PATCH, переименование через `/ingest`, история, права на отдельные теги.

## Решения

- **`PATCH` со scope `ingest`.** Метаданные меняет тот, кто вправе индексировать; `search` не даёт
  права писать.
- **`attrs` - плоский `str: str`** (как в контракте), но с границами: не больше 32 пар, ключ и
  значение не длиннее 64 символов, пустое значение удаляет тег.
- **Пустой `title` отклоняется, а не «сбрасывает имя в OCR».** Явное «вернуть исходное» - отдельное
  действие, которого пока нет; молчаливая подмена выглядела бы как потеря введённого.
- **`404` на неизвестный документ**: `update_document_meta` вернул `None`.

## DoD

| DoD | Где |
|---|---|
| `patch-route` | `PATCH /documents/{document_id}`, scope `ingest`, `404` для неизвестного |
| `attrs-in-list` | `DocumentInfo.attrs` в `GET /documents`, без второго запроса |
| `validation` | лимиты пар/длин, пустое значение удаляет тег, тест на оба случая |
| `tests` | `apps/api/tests/`: права, границы, `schema.d.ts` перегенерирован |
