"""Expected observations for the generated format golden corpus."""


def build_manifest() -> dict[str, object]:
    return {
        "version": 1,
        "cases": [
            {
                "file": "contract_digital.pdf",
                "media_type": "application/pdf",
                "kind": "pdf_digital",
                "expected_pages": 2,
                "must_contain": [
                    "Section 1. Scope of Work",
                    "Left column first line of digital text.",
                    "Left column second line continues here.",
                    "Right column third line after gutter.",
                    "Section 2. Payment Terms",
                ],
                "ordered_substrings": [
                    "Left column second line continues here.",
                    "Right column third line after gutter.",
                ],
                "expected_block_types": ["header", "title", "text", "page_number"],
            },
            {
                "file": "scan_alpha.png",
                "media_type": "image/png",
                "kind": "raster",
                "quality_reference": [
                    {
                        "text": "PNG ALPHA SCAN",
                        "types": ["text"],
                        "boxes": [[0.1, 0.25, 0.45, 0.3166666667]],
                    }
                ],
                "expected_pages": 1,
                "expected_size": [240, 120],
            },
            {
                "file": "scan_table.png",
                "media_type": "image/png",
                "kind": "raster",
                "quality_reference": [
                    {"tables": [[["ITEM", "QTY"], ["PUMP", "12"], ["VALVE", "8"]]]}
                ],
                "expected_pages": 1,
                "expected_size": [320, 160],
            },
            {
                "file": "photo_exif6.jpg",
                "media_type": "image/jpeg",
                "kind": "raster",
                "quality_reference": [{"text": "EXIF6"}],
                "expected_pages": 1,
                "expected_size": [240, 120],
            },
            {
                "file": "raster_sample.webp",
                "media_type": "image/webp",
                "kind": "raster",
                "quality_reference": [{"text": "WEBP RASTER", "types": ["text"]}],
                "expected_pages": 1,
                "expected_size": [220, 110],
            },
            {
                "file": "multipage_scan.tiff",
                "media_type": "image/tiff",
                "kind": "raster",
                "quality_reference": [{"text": "TIFF PAGE 1"}, {"text": "TIFF PAGE 2"}],
                "expected_pages": 2,
                "expected_size": [200, 110],
            },
            {
                "file": "legacy_scan.bmp",
                "media_type": "image/bmp",
                "kind": "raster",
                "quality_reference": [{"text": "BMP RASTER"}],
                "expected_pages": 1,
                "expected_size": [200, 100],
            },
            {
                "file": "animated_doc.gif",
                "media_type": "image/gif",
                "kind": "raster",
                "quality_reference": [{"text": "GIF FRAME 1"}, {"text": "GIF FRAME 2"}],
                "expected_pages": 2,
                "expected_size": [180, 100],
            },
            {
                "file": "procurement_policy.docx",
                "media_type": (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                ),
                "kind": "office",
                "expected_pages": 1,
                "expected_title": "Регламент закупок ООО Альфа",
                "expected_tables": 1,
                "must_contain": [
                    "1. Общие положения",
                    "500 000 руб.",
                    "Проверка поставщика по ИНН",
                    "1 200 000 руб.",
                    "Суммы указаны без учёта НДС 20%.",
                ],
                "expected_block_types": [
                    "header",
                    "title",
                    "text",
                    "list",
                    "table",
                    "footnote",
                    "footer",
                ],
            },
            {
                "file": "budget_2026.xlsx",
                "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "kind": "office",
                "expected_pages": 2,
                "expected_tables": 2,
                "must_contain": [
                    "Смета_2026",
                    "Серверы GPU",
                    "850000",
                    "Резерв",
                    "R-01",
                ],
                "expected_block_types": ["title", "table"],
            },
            {
                "file": "architecture_deck.pptx",
                "media_type": (
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                ),
                "kind": "office",
                "expected_pages": 1,
                "expected_title": "Архитектура индексации 2026",
                "expected_tables": 1,
                "must_contain": [
                    "Архитектура индексации 2026",
                    "OCR Гибрид",
                    "99.5%",
                    "Комментарий докладчика по резервированию узлов.",
                ],
                "expected_block_types": ["title", "table", "footnote"],
            },
            {
                "file": "price_list_ru.csv",
                "media_type": "text/csv",
                "kind": "office",
                "quality_reference": [
                    {
                        "tables": [
                            [
                                ["Код", "Наименование позиции", "Цена, руб."],
                                ["А-101", "Насос центробежный ПН-40", "145000,50"],
                                ["А-102", "Клапан обратный КО-25", "18900,00"],
                            ]
                        ]
                    }
                ],
                "expected_pages": 1,
                "expected_tables": 1,
                "must_contain": [
                    "Насос центробежный ПН-40",
                    "145000,50",
                    "Клапан обратный КО-25",
                ],
                "expected_attrs": {"encoding": "cp1251", "delimiter": ";"},
            },
            {
                "file": "storage_passport.md",
                "media_type": "text/markdown",
                "kind": "office",
                "expected_pages": 1,
                "expected_title": "Паспорт подсистемы хранения",
                "expected_tables": 1,
                "must_contain": [
                    "Обзор архитектуры",
                    "SHA-256 (https://example.org/cas)",
                    "Схема репликации томов",
                    "64 МБ",
                    "def verify_digest(blob: bytes)",
                    "ADR-0033",
                ],
                "expected_block_types": ["title", "text", "figure", "table", "footnote"],
            },
            {
                "file": "operator_guide.html",
                "media_type": "text/html",
                "kind": "office",
                "expected_pages": 1,
                "expected_title": "Инструкция оператора стенда",
                "expected_tables": 1,
                "must_contain": [
                    "Запуск проверки качества",
                    "стенда (https://docs.local/eval)",
                    "make eval",
                    "ocrrag_eval formats",
                ],
                "must_not_contain": ["Выход", "Служебный подвал портала"],
                "expected_block_types": ["title", "text", "table"],
            },
            {
                "file": "order_44_cp1251.txt",
                "media_type": "text/plain",
                "kind": "office",
                "expected_pages": 1,
                "expected_title": "ПРИКАЗ № 44-ОД",
                "expected_tables": 1,
                "must_contain": [
                    "Раздел 1. Назначение ответственных",
                    "Иванов П.С.",
                    "Круглосуточно",
                ],
                "expected_attrs": {"encoding": "cp1251"},
                "expected_block_types": ["title", "text", "list", "table"],
            },
        ],
    }
