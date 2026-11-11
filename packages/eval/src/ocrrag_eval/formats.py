"""Format fidelity benchmark over `data/golden/formats/manifest.json` (ADR-0088)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ocrrag_core import ConfigError, Document, RawDoc
from ocrrag_lib_office import extract_office_document, is_office_or_text
from ocrrag_lib_pdf import extract_digital_pdf_pages, iter_pages, page_count
from ocrrag_lib_storage import sniff_media_type
from ocrrag_lib_uocr_format import attach_tables


@dataclass(frozen=True)
class FormatCaseScore:
    file: str
    media_type: str
    sniff_match: bool
    page_match: bool
    phrase_recall: float
    order_ok: bool
    block_type_recall: float
    table_match: bool
    title_match: bool
    attrs_match: bool
    forbidden_clean: bool

    @property
    def passed(self) -> bool:
        return (
            self.sniff_match
            and self.page_match
            and self.phrase_recall == 1.0
            and self.order_ok
            and self.block_type_recall == 1.0
            and self.table_match
            and self.title_match
            and self.attrs_match
            and self.forbidden_clean
        )


@dataclass(frozen=True)
class FormatBenchmarkSummary:
    total_cases: int
    passed_cases: int
    sniff_accuracy: float
    mean_phrase_recall: float
    mean_block_type_recall: float
    table_accuracy: float
    title_accuracy: float
    cases: tuple[FormatCaseScore, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_cases": self.total_cases,
            "passed_cases": self.passed_cases,
            "sniff_accuracy": round(self.sniff_accuracy, 4),
            "mean_phrase_recall": round(self.mean_phrase_recall, 4),
            "mean_block_type_recall": round(self.mean_block_type_recall, 4),
            "table_accuracy": round(self.table_accuracy, 4),
            "title_accuracy": round(self.title_accuracy, 4),
            "cases": [
                {
                    "file": c.file,
                    "media_type": c.media_type,
                    "passed": c.passed,
                    "sniff_match": c.sniff_match,
                    "page_match": c.page_match,
                    "phrase_recall": round(c.phrase_recall, 4),
                    "order_ok": c.order_ok,
                    "block_type_recall": round(c.block_type_recall, 4),
                    "table_match": c.table_match,
                    "title_match": c.title_match,
                    "attrs_match": c.attrs_match,
                    "forbidden_clean": c.forbidden_clean,
                }
                for c in self.cases
            ],
        }


def _extract_document(data: bytes, filename: str, media_type: str) -> Document:
    sha = hashlib.sha256(data).hexdigest()
    if is_office_or_text(media_type):
        return extract_office_document(
            RawDoc(uri=filename, data=data, media_type=media_type, content_hash=sha)
        )
    if media_type == "application/pdf":
        pages, _, annots = extract_digital_pdf_pages(data, sha[:8])
        attrs = {"ocr": "digital"}
        if annots > 0:
            attrs["dropped_annotations"] = str(annots)
        return attach_tables(
            Document(
                id=sha[:16],
                source=filename,
                content_hash=sha,
                media_type=media_type,
                pages=tuple(pages),
                attrs=attrs,
            )
        )
    raise ConfigError(f"unsupported document kind for {media_type!r}")


def evaluate_format_corpus(corpus_dir: Path) -> FormatBenchmarkSummary:
    """Evaluate every fixture listed in `corpus_dir / manifest.json`."""
    manifest_path = corpus_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ConfigError(f"format manifest not found: {manifest_path}")
    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    case_specs: list[dict[str, Any]] = list(raw_manifest.get("cases", []))
    if not case_specs:
        raise ConfigError(f"format manifest {manifest_path} contains zero cases")

    scores: list[FormatCaseScore] = []
    for spec in case_specs:
        fname = str(spec["file"])
        expected_mt = str(spec["media_type"])
        kind = str(spec["kind"])
        fpath = corpus_dir / fname
        if not fpath.is_file():
            raise ConfigError(f"missing golden fixture: {fpath}")
        data = fpath.read_bytes()
        sniffed = sniff_media_type(data, hint=fname)
        sniff_match = sniffed == expected_mt

        if kind == "raster":
            cnt = page_count(data, expected_mt)
            rendered = list(iter_pages(data, media_type=expected_mt, dpi=200, max_side=2400))
            exp_size = spec.get("expected_size")
            size_ok = True
            if exp_size and rendered:
                size_ok = [rendered[0].width, rendered[0].height] == list(exp_size)
            scores.append(
                FormatCaseScore(
                    file=fname,
                    media_type=expected_mt,
                    sniff_match=sniff_match,
                    page_match=(cnt == int(spec["expected_pages"]) and size_ok),
                    phrase_recall=1.0,
                    order_ok=True,
                    block_type_recall=1.0,
                    table_match=True,
                    title_match=True,
                    attrs_match=True,
                    forbidden_clean=True,
                )
            )
            continue

        doc = _extract_document(data, fname, expected_mt)
        page_match = len(doc.pages) == int(spec["expected_pages"])
        all_blocks = [b for p in doc.pages for b in p.blocks]
        joined_text = "\n".join(b.text for b in all_blocks)
        block_types = {b.type for b in all_blocks}

        must_contain: list[str] = list(spec.get("must_contain", []))
        if must_contain:
            hits = sum(1 for needle in must_contain if needle in joined_text)
            phrase_recall = hits / len(must_contain)
        else:
            phrase_recall = 1.0

        ordered_subs: list[str] = list(spec.get("ordered_substrings", []))
        order_ok = True
        if len(ordered_subs) >= 2:
            positions = [joined_text.find(sub) for sub in ordered_subs]
            order_ok = all(pos >= 0 for pos in positions) and positions == sorted(positions)

        exp_btypes: list[str] = list(spec.get("expected_block_types", []))
        if exp_btypes:
            bt_hits = sum(1 for bt in exp_btypes if bt in block_types)
            block_type_recall = bt_hits / len(exp_btypes)
        else:
            block_type_recall = 1.0

        exp_tables = spec.get("expected_tables")
        actual_tables = sum(len(b.tables) for b in all_blocks)
        table_match = True if exp_tables is None else (actual_tables == int(exp_tables))

        exp_title = spec.get("expected_title")
        title_match = True if exp_title is None else (doc.title == str(exp_title))

        exp_attrs: dict[str, str] = dict(spec.get("expected_attrs", {}))
        attrs_match = all(doc.attrs.get(k) == v for k, v in exp_attrs.items())

        must_not: list[str] = list(spec.get("must_not_contain", []))
        forbidden_clean = all(bad not in joined_text for bad in must_not)

        scores.append(
            FormatCaseScore(
                file=fname,
                media_type=expected_mt,
                sniff_match=sniff_match,
                page_match=page_match,
                phrase_recall=phrase_recall,
                order_ok=order_ok,
                block_type_recall=block_type_recall,
                table_match=table_match,
                title_match=title_match,
                attrs_match=attrs_match,
                forbidden_clean=forbidden_clean,
            )
        )

    n = len(scores)
    return FormatBenchmarkSummary(
        total_cases=n,
        passed_cases=sum(1 for s in scores if s.passed),
        sniff_accuracy=sum(1 for s in scores if s.sniff_match) / n,
        mean_phrase_recall=sum(s.phrase_recall for s in scores) / n,
        mean_block_type_recall=sum(s.block_type_recall for s in scores) / n,
        table_accuracy=sum(1 for s in scores if s.table_match) / n,
        title_accuracy=sum(1 for s in scores if s.title_match) / n,
        cases=tuple(scores),
    )
