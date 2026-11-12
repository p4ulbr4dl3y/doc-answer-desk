---
id: s1-ocr-reliability
owner: session-1
scope:
  - packages/lib-pdf/**
  - packages/plugin-ocr-hybrid/**
depends_on: [s1-ocr-hybrid]
status: doing
dod:
  - digital-layout-defects-escalate-to-ocr
  - coverage-ignores-plates-and-shadows
  - regression-fixtures-for-both-defects
  - experiment-report-with-before-after
  - make-check-green
---

# s1-ocr-reliability: два входа в гейт качества OCR

## Цель
Гейт ADR-0093 закрывает индексацию при `status != accepted`, но оба признака, по которым
он решает, врут: цифровой путь доверяет здоровому `full_text` при испорченной вёрстке, а
проверка полноты считает заливки и тени за текст. Задача — закрыть тихую порчу цифровых
страниц и убрать ложные отказы, не ослабляя настоящие.

## Дефекты (измерены на `data/bench/ocr_corpus`)
1. `rotated_contract_ru`: слой 321 знак = блоки 321 знак, все знаки в двух вертикальных
   блоках — страница проходила как `digital`/`accepted`, CER против эталона 0.608.
2. `/Users/yegor/i.webp` и `photo_warped_ru`: плашка `rgb(119,168,120)` (яркость 148) и
   тень фотографии давали незакрытые «чернила» 0.417 и 0.495 при пороге 0.35 → `OcrFailed`
   и `needs_review` на верно прочитанных страницах.

## DoD
- `digital_page_defect` возвращает `text_layer_lost` / `vertical_text`; при дефекте страница
  читается движком, причина — в `hybrid.page.N.native_bypass_rejected`.
- Проверка полноты считает штрихи, а не тёмные пиксели; порог 0.35 не меняется; контроль
  «один блок из десяти» по-прежнему даёт `uncovered_foreground`.
- Регрессионные тесты: `packages/plugin-ocr-hybrid/tests/test_digital_trust.py`,
  `packages/lib-pdf/tests/test_completeness.py`, `test_completeness_routing.py`.
- Отчёт: `docs/experiments/2026-11-12-ocr-reliability-digital-trust-and-coverage.md`,
  ADR-0100.
- `make check` зелёный.

## Вне scope
Тёмная тема, крупный шрифт на растре, порядок ячеек цифровой таблицы, `paddlex[ocr]` в
extra `paddle`, отсутствующий eval-харнесс корпуса — перечислены в ADR-0100 и отчёте.
