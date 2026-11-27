"""Eval harness entry point: run a recorded corpus through a pipeline, then gate a change.

    python -m ocrrag_eval run --spec configs/experiments/replay-giga.yaml \\
        --corpus ~/work/corpus/distill-ocr/pages --out snapshot.json
    python -m ocrrag_eval gate --baseline baseline.json --current snapshot.json

`run` ingests, builds span questions (or reads a dataset), retrieves and writes a snapshot.
`--smoke` swaps the model and the database for deterministic services, so the same code path
runs in CI. The CLI is the only place that prints; the library returns data.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import anyio
from ocrrag_core import ConfigError, OcrRagError, Spec

from .corpus import RECORDING_PATTERN
from .dataset import load_dataset, load_predictions, write_dataset, write_predictions
from .format_ocr import run_raster_ocr
from .formats import evaluate_format_corpus
from .metrics import (
    ANSWER_METRICS,
    applicable_answer_metrics,
    evaluate,
    evaluate_answers,
    write_question_scores,
)
from .runner import EvalRun, run_eval
from .snapshot import (
    DROP_TOLERANCE,
    EvalRegression,
    compare,
    load_snapshot,
    make_snapshot,
    write_snapshot,
)


def main(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return anyio.run(_run, _with_paths(args))
        if args.command == "score":
            return _score(args)
        if args.command == "formats":
            return _formats(args)
        return _gate(args)
    except (OcrRagError, EvalRegression) as exc:
        sys.stderr.write(f"eval: {exc}\n")
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ocrrag_eval", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="ingest a corpus, score a dataset, write a snapshot")
    run.add_argument("--spec", required=True, help="pipeline spec (yaml)")
    run.add_argument("--corpus", required=True, help="directory of corpus documents")
    run.add_argument(
        "--corpus-pattern",
        default=RECORDING_PATTERN,
        help=(
            "glob of the corpus files: '*.jsonl' is a recording (the bytes are the pages), "
            "'*.pdf' are real documents whose pages the replay engine finds via markup_dir"
        ),
    )
    run.add_argument("--out", required=True, help="snapshot path to write")
    run.add_argument("--dataset", default="", help="JSONL dataset; default: build spans")
    run.add_argument("--dataset-out", default="", help="write the generated dataset here")
    run.add_argument("--spans-per-document", type=int, default=5)
    run.add_argument("--limit", type=int, default=None, help="first N documents only")
    run.add_argument("--tokenizer", default="", help="override chunker.tokenizer_path")
    run.add_argument("--max-tokens", type=int, default=0, help="override options.chunk.max_tokens")
    run.add_argument("--overlap", type=int, default=-1, help="override options.chunk.overlap")
    run.add_argument(
        "--strict-parse",
        action="store_true",
        help="replay: skip pages the pre-tolerance parser refuses (a separate namespace)",
    )
    run.add_argument("--k", type=int, default=0, help="hits per question; default: spec k")
    run.add_argument(
        "--smoke",
        action="store_true",
        help="register the smoke embedder and the in-memory store (no model, no database)",
    )
    run.add_argument(
        "--embed-cache",
        default="",
        help="sqlite file of cached embeddings: reuse vectors across runs of the same corpus",
    )
    run.add_argument(
        "--rerank-cache",
        default="",
        help="sqlite file of cached rerank scores: reuse (query, chunk) pairs across runs",
    )
    run.add_argument(
        "--scores-out",
        default="",
        help="JSONL of per-question metric values, for a paired bootstrap",
    )
    run.add_argument(
        "--split",
        default="",
        choices=("", "dev", "heldout"),
        help="score only one side of a partitioned dataset (default: the whole file)",
    )
    run.add_argument(
        "--answers",
        action="store_true",
        help="ask the answerer too; the run then needs an answerer stage in the spec",
    )
    run.add_argument(
        "--escalate",
        action="store_true",
        default=False,
        help="allow primary answerer to escalate on refusal (ADR-0035)",
    )
    run.add_argument(
        "--predictions-out",
        default="",
        help="JSONL recording of predictions (with answers when --answers is set)",
    )
    run.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="resume an interrupted run from existing --predictions-out file",
    )
    run.add_argument(
        "--answer-scores-out",
        default="",
        help="JSONL of per-question answer metric values, for a paired bootstrap",
    )
    run.add_argument(
        "--trace-out",
        default="",
        help="JSONL of answerer transcripts and loop counters (needs --answers)",
    )

    score = commands.add_parser("score", help="score recorded predictions, no pipeline")
    score.add_argument("--dataset", required=True, help="JSONL dataset, already resolved")
    score.add_argument("--predictions", required=True, help="JSONL recorded predictions")
    score.add_argument("--out", required=True, help="snapshot path to write")
    score.add_argument("--namespace", required=True, help="namespace of the recorded run")
    score.add_argument("--k", type=int, default=0, help="hits per question of the recorded run")

    gate = commands.add_parser("gate", help="fail when a metric dropped beyond tolerance")
    gate.add_argument("--baseline", required=True)
    gate.add_argument("--current", required=True)
    gate.add_argument("--tolerance", type=float, default=DROP_TOLERANCE)

    formats = commands.add_parser(
        "formats", help="evaluate multi-format golden corpus extraction fidelity"
    )
    formats.add_argument(
        "--corpus",
        default="data/golden/formats",
        help="directory containing format fixtures and manifest.json",
    )
    formats.add_argument("--out", default="", help="optional JSON report path")
    formats.add_argument(
        "--ocr-plugin", default="", help="run this registered OCR plugin on annotated rasters"
    )
    formats.add_argument("--ocr-settings", default="{}", help="OCR settings as a JSON object")
    for name in ("max-cer", "max-wer", "min-cell-f1", "min-bbox-iou"):
        formats.add_argument(
            "--" + name, type=float, default=None, help="optional OCR-only quality gate"
        )
    return parser


class _Report(Spec):
    """What `run` prints: counts, identity and scores, never the whole prediction set."""

    documents: int
    pages: int
    skipped_pages: int
    recovered_blocks: int
    dropped_blocks: int
    unknown_labels: int
    chunks: int
    questions: int
    namespace: str
    metrics: dict[str, float]
    snapshot: str
    answer_metrics: dict[str, float] | None = None
    answer_metrics_missing: list[str] | None = None
    cache: dict[str, float | int | str] | None = None
    rerank_cache: dict[str, float | int | str] | None = None


def _with_paths(args: argparse.Namespace) -> argparse.Namespace:
    """Turn CLI strings into `Path`s in sync code: the async body must not touch the filesystem."""
    args.out = Path(args.out).expanduser()
    args.dataset = Path(args.dataset).expanduser() if args.dataset else None
    args.dataset_out = Path(args.dataset_out).expanduser() if args.dataset_out else None
    args.scores_out = Path(args.scores_out).expanduser() if args.scores_out else None
    args.predictions_out = Path(args.predictions_out).expanduser() if args.predictions_out else None
    args.answer_scores_out = (
        Path(args.answer_scores_out).expanduser() if args.answer_scores_out else None
    )
    args.trace_out = Path(args.trace_out).expanduser() if args.trace_out else None
    return args


async def _run(args: argparse.Namespace) -> int:
    result = await run_eval(
        spec_path=args.spec,
        corpus_path=args.corpus,
        smoke=args.smoke,
        dataset_path=args.dataset,
        spans_per_document=args.spans_per_document,
        limit=args.limit,
        tokenizer=args.tokenizer,
        max_tokens=args.max_tokens,
        overlap=args.overlap,
        strict_parse=args.strict_parse,
        k=args.k,
        embed_cache=args.embed_cache or None,
        rerank_cache=args.rerank_cache or None,
        split=args.split,
        answers=args.answers,
        escalate=args.escalate,
        predictions_out=args.predictions_out,
        resume=args.resume,
        trace_out=args.trace_out,
        corpus_pattern=args.corpus_pattern,
    )
    if args.dataset_out:
        write_dataset(args.dataset_out, result.dataset)
    if args.scores_out:
        write_question_scores(args.scores_out, result.per_question)
    if args.predictions_out:
        write_predictions(args.predictions_out, result.predictions)
    if args.answer_scores_out:
        write_question_scores(args.answer_scores_out, result.answer_per_question)
    write_snapshot(args.out, result.snapshot)
    report = _Report(
        documents=result.documents,
        pages=result.pages,
        skipped_pages=result.skipped_pages,
        recovered_blocks=result.recovered_blocks,
        dropped_blocks=result.dropped_blocks,
        unknown_labels=result.unknown_labels,
        chunks=result.chunks,
        questions=len(result.dataset.questions),
        namespace=result.snapshot.namespace,
        metrics=result.metrics,
        answer_metrics=result.answer_metrics,
        answer_metrics_missing=_missing_answer_metrics(result.answer_metrics),
        snapshot=str(args.out),
        cache=_cache_report(result),
        rerank_cache=_rerank_cache_report(result),
    )
    sys.stdout.write(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    )
    return 0


class _ScoreReport(Spec):
    """What `score` prints: identity and scores of a recorded run, no pipeline counts."""

    dataset: str
    questions: int
    namespace: str
    k: int
    metrics: dict[str, float]
    answer_metrics: dict[str, float] | None = None
    answer_metrics_missing: list[str] | None = None
    snapshot: str


def _score(args: argparse.Namespace) -> int:
    """Re-score a recorded run: no model, no database, same metric definitions as `run`."""
    dataset = load_dataset(Path(args.dataset).expanduser())
    predictions = load_predictions(Path(args.predictions).expanduser())
    metrics = evaluate(predictions, dataset.questions)
    answer_metrics: dict[str, float] | None = None
    if any(prediction.answer is not None for prediction in predictions):
        names = applicable_answer_metrics(predictions, dataset.questions)
        if names:
            answer_metrics = evaluate_answers(predictions, dataset.questions, names=names)
    out = Path(args.out).expanduser()
    write_snapshot(
        out,
        make_snapshot(
            dataset=dataset,
            namespace=args.namespace,
            k=args.k,
            metrics=metrics,
            answer_metrics=answer_metrics,
        ),
    )
    report = _ScoreReport(
        dataset=dataset.name,
        questions=len(dataset.questions),
        namespace=args.namespace,
        k=args.k,
        metrics=metrics,
        answer_metrics=answer_metrics,
        answer_metrics_missing=_missing_answer_metrics(answer_metrics),
        snapshot=str(out),
    )
    sys.stdout.write(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    )
    return 0


def _missing_answer_metrics(answer_metrics: dict[str, float] | None) -> list[str] | None:
    """Answer metrics this run could not score: no denominator, not a zero."""
    if answer_metrics is None:
        return None
    return sorted(set(ANSWER_METRICS) - set(answer_metrics))


def _cache_report(result: EvalRun) -> dict[str, float | int | str] | None:
    cache = result.cache
    if cache is None:
        return None
    return {
        "path": cache.path,
        "scope": cache.scope,
        "texts": cache.texts,
        "hits": cache.hits,
        "misses": cache.misses,
        "hit_rate": round(cache.hit_rate, 4),
    }


def _rerank_cache_report(result: EvalRun) -> dict[str, float | int | str] | None:
    cache = result.rerank_cache
    if cache is None:
        return None
    return {
        "path": cache.path,
        "scope": cache.scope,
        "pairs": cache.pairs,
        "hits": cache.hits,
        "misses": cache.misses,
        "hit_rate": round(cache.hit_rate, 4),
    }


def _gate(args: argparse.Namespace) -> int:
    baseline = load_snapshot(Path(args.baseline).expanduser())
    current = load_snapshot(Path(args.current).expanduser())
    regressions = compare(baseline, current, tolerance=args.tolerance)
    if regressions:
        raise EvalRegression(regressions)
    sys.stdout.write(
        f"eval: no regression beyond {args.tolerance:.4f} "
        f"({len(current.scores)} metrics, dataset {current.dataset!r})\n"
    )
    return 0


def _formats(args: argparse.Namespace) -> int:
    corpus = Path(args.corpus).expanduser()
    predictions = None
    if args.ocr_plugin:
        try:
            settings = json.loads(args.ocr_settings)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"invalid OCR settings JSON: {exc}") from exc
        if not isinstance(settings, dict):
            raise ConfigError("OCR settings must be a JSON object")
        predictions = anyio.run(run_raster_ocr, corpus, args.ocr_plugin, settings)
    elif args.ocr_settings != "{}":
        raise ConfigError("--ocr-settings requires --ocr-plugin")
    summary = evaluate_format_corpus(corpus, ocr_predictions=predictions)
    report = summary.to_dict()
    thresholds = {
        "cer": args.max_cer,
        "wer": args.max_wer,
        "cell_f1": args.min_cell_f1,
        "bbox_iou": args.min_bbox_iou,
    }
    if any(value is not None for value in thresholds.values()) and not args.ocr_plugin:
        raise ConfigError("OCR quality gates require --ocr-plugin")
    failures = []
    for metric, threshold in thresholds.items():
        if threshold is None:
            continue
        if not threshold >= 0 or (metric in ("cell_f1", "bbox_iou") and threshold > 1):
            raise ConfigError(f"invalid {metric} threshold: {threshold}")
        value = report["ocr_quality"][metric]["mean"]
        if value is None:
            raise ConfigError(f"no OCR annotations for {metric}")
        if (metric in ("cer", "wer") and value > threshold) or (
            metric in ("cell_f1", "bbox_iou") and value < threshold
        ):
            failures.append(f"{metric}={value:.4f} threshold={threshold}")
    report["ocr_quality_gate_failures"] = failures
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    sys.stdout.write(payload)
    if failures:
        raise ConfigError("OCR quality gate failed: " + ", ".join(failures))
    if summary.passed_cases != summary.total_cases:
        raise ConfigError(
            f"format benchmark failed: {summary.passed_cases}/{summary.total_cases} cases passed"
        )
    return 0
