---
id: s2-branch-hygiene
owner: session-2
scope:
  - scripts/arch_check.py
  - packages/core/tests/test_arch_rules.py
  - packages/lib-pdf/tests/test_render.py
  - docs/tasks/s2-branch-hygiene.md
depends_on: []
status: doing
dod: [pixel-hash-pins-pixels, extras-are-declared, make-check-green]
---

# s2-branch-hygiene: `make check` снова зелёный на чистом дереве

## Почему
Ветка `feat/s1-answerer-escalation` не проходила `make check` на чистом checkout. Обе поломки не
связаны с задачей про адаптер, но и не давали открыть PR: линтер падал на устаревшем хеше в
`lib-pdf`, а `ARCH028` ругался на легальный импорт из extra.

## Что починено

**`packages/lib-pdf/tests/test_render.py` — хеш пинил не то.** Тест требовал совпадения sha256
PNG-файла со константой `d44ae0fc…`, которая не воспроизводится ни на одном pypdfium2
(4.30, 5.0, 5.6, 5.13, 5.14 дают одно и то же `7e2a917d…`, то есть растеризация стабильна, а
константа снята не с этого кода). Причина хрупкости глубже: PNG-байты — это вывод zlib-кодека
Pillow, они меняются от сборки к сборке при идентичной картинке. Bbox в индексе привязан к
**пикселям**, а не к контейнеру, поэтому тест теперь хеширует распакованный RGB
(`52d039dd…`, 240×160) и отдельно проверяет размер PNG.

**`ARCH028` — extra не считался зависимостью.** `plugin-ocr-paddle` импортирует `paddleocr`
внутри `build_recognizer` под `except ImportError` и объявляет его в
`[project.optional-dependencies].paddle`. Это обещание пользователю, просто с более лёгкой базовой
установкой; линтер смотрел только `[project].dependencies`. Теперь `Package.extras` читается из
`pyproject.toml`, а `Package.declared` собирает все дистрибутивы — обязательные и опциональные.
Тест `test_an_import_offered_as_an_extra_is_declared` держит обе стороны: импорт из extra
разрешён, импорт вне extra по-прежнему `ARCH028`.

## Заодно
`apps/api/src/ocrrag_api/app.py` и `services/src/ocrrag_services/sessions.py` были закоммичены
неформатированными — `ruff format` их переформатировал, поведение не менялось.

## Критерий готовности
`make check` на чистом дереве (отдельный `git worktree`, чтобы не трогать чужие незакоммиченные
правки) проходит целиком.
