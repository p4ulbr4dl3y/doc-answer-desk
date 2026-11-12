# Надёжность гибридного OCR: доверие к слою текста и чернила покрытия — 2026-11-12

Проверка двух входов в гейт качества ADR-0093 на живом стеке и на корпусе
`data/bench/ocr_corpus`. Изменения: `digital_page_defect` в
`packages/plugin-ocr-hybrid` (ADR-0100) и `_stroke_foreground` в
`packages/lib-pdf/completeness.py`.

**Окружение.** Mac, локальный стек MLX: VLM `Unlimited-OCR-2` на `127.0.0.1:8099`,
fast `PaddleOCR PP-OCRv6`, настройки — стадия `ocr` из `configs/pipeline/mac-mlx.yaml`.
Корпус: 9 страниц PDF (7 цифровых, 2 растровых), эталон `ground_truth.jsonl`.
Порог `max_uncovered_ink_fraction` не менялся (0.35).

## Модель без моделей: `scripts/ocr_reliability_probe.py`

Детерминированная проба только на геометрии PDF и растеризации. Контроль `keep1` —
оставлен один блок из десяти: проверка полноты обязана это заметить.

```
uv run python scripts/ocr_reliability_probe.py data/bench/ocr_corpus
```

До правки `rotated_contract_ru` проходил как `digital`; после — `vertical_text`:

| страница | слой | блоки | tall-блоки | trust | coverage | keep1 |
|---|---|---|---|---|---|---|
| contract_table_ru | 970 | 970 | 3 | — | — | uncovered_foreground |
| invoice_amounts_ru | 677 | 677 | 0 | — | — | uncovered_foreground |
| multipage_appendix_ru p0 | 970 | 970 | 3 | — | — | uncovered_foreground |
| multipage_appendix_ru p1 | 491 | 491 | 3 | — | — | uncovered_foreground |
| rotated_contract_ru | 321 | 321 | 2 | **vertical_text** | — | — |
| small_print_ru | 733 | 733 | 3 | — | — | uncovered_foreground |
| twocol_reglament_ru | 771 | 771 | 0 | — | — | uncovered_foreground |
| photo_warped_ru | 0 | 0 | 0 | — | coverage_unavailable | coverage_unavailable |
| scan_noise_ru | 0 | 0 | 0 | — | — | — |

`tall=3` у страниц с таблицей — это ячейки шапки; порог 0.5 по доле знаков они не
набирают, страница остаётся цифровой. `coverage=—` на цифровых страницах — не
«проверено», а «не найдено проблемы».

### Чернила: было → стало

Доля незакрытых «чернил» на тех же растрах (`raster_coverage_reason`, порог 0.35):

| страница | было (яркость < 160) | стало (штрихи) | исход до | исход после |
|---|---|---|---|---|
| photo_warped_ru | 0.495 | 0.041 | needs_review | accepted |
| `/Users/yegor/i.webp` | 0.417 | 0.02 | OcrFailed | accepted |
| scan_noise_ru | 0.000 | 0.000 | needs_review | needs_review |
| цифровые страницы | 0.000 | 0.000 | digital | digital |

Плашка заголовка `rgb(119,168,120)` (яркость ≈148) и тень фотографии прежде считались
текстом. Порог 0.35 не двигался: под него подстраивалась модель, а не наоборот.

## Живой стек: тихая порча против правильного отказа

`rotated_contract_ru` — цифровой PDF с поворотом. До правки он проходил цифровым путём
как `accepted`, после правки движок перечитывает страницу.

| страница | статус до | CER до | статус после | путь после | CER после |
|---|---|---|---|---|---|
| rotated_contract_ru | accepted | 0.608 | accepted | vlm | 0.016 |
| photo_warped_ru | needs_review | — | accepted | vlm | см. ниже |
| scan_noise_ru | needs_review | — | needs_review | fast | — |

Проверка на живом VLM (`:8099`, `check_completeness: true`):

```
rotated_contract_ru  route=vlm     status=accepted  rejected=vertical_text       CER 0.608 -> 0.016
photo_warped_ru      route=vlm     status=accepted  rejected=large_raster_or_form
contract_table_ru    route=digital status=accepted
scan_noise_ru        route=fast    status=needs_review validation=numeric_conflict
/Users/yegor/i.webp  route=vlm     status=accepted  (было OcrFailed)
```

`scan_noise_ru` остаётся отклонённой: fast-движок прочитал 207 знаков из 795 и перепутал
числа (`numeric_conflict`), VLM-кандидат теряет числа — гейт закрыт, как и задумано.

## Что эти цифры не доказывают

- **CER по этому корпусу не сравним между страницами.** Эталон табличных страниц (795
  знаков) не содержит содержимого таблицы, а гипотеза содержит: у `photo_warped_ru` 1509
  знаков против 795 в эталоне, отсюда CER 0.904 при верном чтении. Число CER здесь
  годится только для страницы без таблицы (`rotated_contract_ru`).
- `photo_warped_ru` и `scan_noise_ru` помечены `expect_degraded`; их результат — про
  поведение гейта, а не про качество OCR.
- Один прогон, одна машина, один набор моделей. Цифры не переносятся на другой стек.

## Что осталось

- Тёмная тема: разрез по яркости на тёмном фоне не даёт свидетельства (ADR-0100).
- Крупный шрифт на растре: штрих толще фильтра читается как плашка.
- Порядок ячеек цифровой таблицы: XY-cut режет страницу по колонкам (ADR-0100).
- `paddlex[ocr]` не входит в extra `paddle`, поэтому `tables: true` тихо деградирует до
  «таблицы читаются как текст», когда fast-движок работает без VLM.
- Регрессионный набор корпуса: `eval/`, `apps/ml` и `scripts/make_ocr_eval_docs.py`
  упомянуты в `data/bench/ocr_corpus/README.md`, но в репозитории отсутствуют.
