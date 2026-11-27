# ADR-0001: typed IR, no library types across ports

Статус: accepted (2026-04-27)

## Контекст

OCR-движки, эмбеддеры и БД говорят на своих типах: `PIL.Image`, `np.ndarray`, `torch.Tensor`,
ORM-модели. Если пропустить их через контракт порта, ядро потянет `torch`, а плагин на ONNX
станет несовместим. То же с `metadata: dict`, как в LangChain: каждый плагин кладёт своё,
разбор превращается в `if "table_id" in metadata`.

## Решение

1. Весь обмен между ядром и плагинами — pydantic-модели из `ocrrag_core.types`,
   `model_config = ConfigDict(extra="forbid", frozen=True)`.
2. На границах только примитивы: `bytes`, `tuple[float, ...]`, `str`, `int`.
   Никаких `PIL/numpy/torch/ORM` типов.
3. Единственное послабление — `attrs: dict[str, str]` для плоских скалярных атрибутов.
   Никаких вложенных структур и произвольных объектов.
4. Идентификаторы (`Block.id`, `Chunk.id`, `Document.id`) — детерминированные строки,
   их стабильность проверяет conformance.

## Следствия

- Ядро остаётся тонким: `import ocrrag_core` не тянет ML/UI/БД (тест `test_import_hygiene`).
- Плагины можно писать на разных рантаймах: контракт = данные, не объекты.
- Оверхед на сериализацию/валидацию pydantic — приемлемо на фоне OCR/LLM.
- Расширение IR (например, координаты таблиц) — только через `port@N+1` и ADR.
