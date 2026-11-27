"""Format fidelity benchmark over `data/golden/formats/manifest.json` (ADR-0088)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Any

from ocrrag_core import ConfigError, Document, RawDoc
from ocrrag_lib_office import extract_office_document, is_office_or_text
from ocrrag_lib_pdf import extract_digital_pdf_pages, iter_pages, page_count
from ocrrag_lib_storage import sniff_media_type
from ocrrag_lib_uocr_format import attach_tables

from .format_quality import score_quality


@dataclass(frozen=True)
class FormatCaseScore:
    file: str
    media_type: str
    sniff_match: bool
    page_match: bool
    phrase_recall: float | None
    order_ok: bool | None
    block_type_recall: float | None
    table_match: bool | None
    title_match: bool | None
    attrs_match: bool | None
    forbidden_clean: bool | None
    quality: dict[str, Any] | None = None
    ocr_evaluated: bool = False

    @property
    def passed(self) -> bool:
        return (
            self.sniff_match
            and self.page_match
            and self.phrase_recall in (None, 1.0)
            and self.order_ok is not False
            and self.block_type_recall in (None, 1.0)
            and self.table_match is not False
            and self.title_match is not False
            and self.attrs_match is not False
            and self.forbidden_clean is not False
        )


@dataclass(frozen=True)
class FormatBenchmarkSummary:
    total_cases: int
    passed_cases: int
    sniff_accuracy: float
    mean_phrase_recall: float | None
    mean_block_type_recall: float | None
    table_accuracy: float | None
    title_accuracy: float | None
    cases: tuple[FormatCaseScore, ...]

    def to_dict(self) -> dict[str, Any]:
        def aggregate(ocr_only: bool) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for metric in ("cer", "wer", "cell_f1", "bbox_iou", "block_type_f1"):
                entries = [
                    c.quality[metric]
                    for c in self.cases
                    if c.quality is not None and (not ocr_only or c.ocr_evaluated)
                ]
                count = sum(e["pages"] for e in entries)
                result[metric] = {
                    "pages": count,
                    "mean": (
                        sum(e["mean"] * e["pages"] for e in entries if e["pages"]) / count
                        if count
                        else None
                    ),
                }
            return result

        return {
            "quality": aggregate(False),
            "ocr_quality": aggregate(True),
            "total_cases": self.total_cases,
            "passed_cases": self.passed_cases,
            "sniff_accuracy": round(self.sniff_accuracy, 4),
            "mean_phrase_recall": round(self.mean_phrase_recall, 4)
            if self.mean_phrase_recall is not None
            else None,
            "mean_block_type_recall": round(self.mean_block_type_recall, 4)
            if self.mean_block_type_recall is not None
            else None,
            "table_accuracy": round(self.table_accuracy, 4)
            if self.table_accuracy is not None
            else None,
            "title_accuracy": round(self.title_accuracy, 4)
            if self.title_accuracy is not None
            else None,
            "cases": [
                {
                    "file": c.file,
                    "media_type": c.media_type,
                    "passed": c.passed,
                    "sniff_match": c.sniff_match,
                    "page_match": c.page_match,
                    "phrase_recall": round(c.phrase_recall, 4)
                    if c.phrase_recall is not None
                    else None,
                    "order_ok": c.order_ok,
                    "block_type_recall": round(c.block_type_recall, 4)
                    if c.block_type_recall is not None
                    else None,
                    "table_match": c.table_match,
                    "title_match": c.title_match,
                    "attrs_match": c.attrs_match,
                    "forbidden_clean": c.forbidden_clean,
                    "quality": c.quality,
                    "ocr_evaluated": c.ocr_evaluated,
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


def evaluate_format_corpus(
    corpus_dir: Path, *, ocr_predictions: dict[str, Document] | None = None
) -> FormatBenchmarkSummary:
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
            if (
                ocr_predictions is not None
                and "quality_reference" in spec
                and fname not in ocr_predictions
            ):
                raise ConfigError(f"missing OCR prediction for {fname}")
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
                    page_match=(
                        cnt == int(spec["expected_pages"])
                        and size_ok
                        and (
                            ocr_predictions is None
                            or fname not in ocr_predictions
                            or {p.index for p in ocr_predictions[fname].pages}
                            == set(range(int(spec["expected_pages"])))
                        )
                    ),
                    phrase_recall=None,
                    order_ok=None,
                    block_type_recall=None,
                    table_match=None,
                    title_match=None,
                    attrs_match=None,
                    forbidden_clean=None,
                    ocr_evaluated=(
                        ocr_predictions is not None
                        and fname in ocr_predictions
                        and "quality_reference" in spec
                    ),
                    quality=(
                        score_quality(ocr_predictions[fname], spec["quality_reference"])
                        if ocr_predictions is not None
                        and fname in ocr_predictions
                        and "quality_reference" in spec
                        else None
                    ),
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
            phrase_recall = None

        ordered_subs: list[str] = list(spec.get("ordered_substrings", []))
        order_ok = None
        if len(ordered_subs) >= 2:
            positions = [joined_text.find(sub) for sub in ordered_subs]
            order_ok = all(pos >= 0 for pos in positions) and positions == sorted(positions)

        exp_btypes: list[str] = list(spec.get("expected_block_types", []))
        if exp_btypes:
            bt_hits = sum(1 for bt in exp_btypes if bt in block_types)
            block_type_recall = bt_hits / len(exp_btypes)
        else:
            block_type_recall = None

        exp_tables = spec.get("expected_tables")
        actual_tables = sum(len(b.tables) for b in all_blocks)
        table_match = None if exp_tables is None else (actual_tables == int(exp_tables))

        exp_title = spec.get("expected_title")
        title_match = None if exp_title is None else (doc.title == str(exp_title))

        exp_attrs: dict[str, str] = dict(spec.get("expected_attrs", {}))
        attrs_match = (
            all(doc.attrs.get(k) == v for k, v in exp_attrs.items()) if exp_attrs else None
        )

        must_not: list[str] = list(spec.get("must_not_contain", []))
        forbidden_clean = all(bad not in joined_text for bad in must_not) if must_not else None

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
                quality=(
                    score_quality(doc, spec["quality_reference"])
                    if "quality_reference" in spec
                    else None
                ),
            )
        )

    def mean(values: list[float]) -> float | None:
        return fmean(values) if values else None

    n = len(scores)
    return FormatBenchmarkSummary(
        total_cases=n,
        passed_cases=sum(1 for s in scores if s.passed),
        sniff_accuracy=sum(1 for s in scores if s.sniff_match) / n,
        mean_phrase_recall=mean([s.phrase_recall for s in scores if s.phrase_recall is not None]),
        mean_block_type_recall=mean(
            [s.block_type_recall for s in scores if s.block_type_recall is not None]
        ),
        table_accuracy=mean([float(s.table_match) for s in scores if s.table_match is not None]),
        title_accuracy=mean([float(s.title_match) for s in scores if s.title_match is not None]),
        cases=tuple(scores),
    )
