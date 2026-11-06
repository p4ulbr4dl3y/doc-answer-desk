"""The per-backend worker thread: paddle must be entered from one thread, always."""

from __future__ import annotations

import io
import threading
from typing import Any, ClassVar

import anyio
import pytest
from ocrrag_core import ConfigError, OcrFailed
from ocrrag_plugin_ocr_paddle.backend import (
    PaddleLayout,
    PaddleRecognizer,
    PaddleTableParser,
    Worker,
)
from PIL import Image


def test_worker_keeps_calls_on_one_thread_across_event_loops() -> None:
    # Paddle keeps process-wide state bound to the thread that ran inference: after a
    # layout pass, a second page in a fresh event loop died with `std::exception`.
    worker = Worker("test")
    try:
        built = worker.call(threading.get_ident)
        first = anyio.run(worker.run, threading.get_ident)
        second = anyio.run(worker.run, threading.get_ident)
    finally:
        worker.aclose()

    assert built == first == second
    assert first != threading.get_ident()


class _CountingWorker(Worker):
    def __init__(self) -> None:
        super().__init__("test")
        self.closed = False

    def aclose(self) -> None:
        self.closed = True
        super().aclose()


async def test_layout_close_shuts_down_its_worker() -> None:
    # Every backend owns an OS thread; a close that drops the model but keeps the pool
    # leaks the thread for the life of the process.
    worker = _CountingWorker()
    layout = PaddleLayout(object(), worker)

    await layout.aclose()

    assert worker.closed is True


# --- the model dict -> Line/Region/table mapping ---------------------------
# The fakes above stand in for these classes, so this layer was never executed. Paddle
# returns plain dicts, and the dialect differs between builds: `rec_boxes` is new, older
# weights only ship `rec_polys`. One test per accepted shape, no weights involved.


def _png(size: tuple[int, int] = (12, 8)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


class _Pipeline:
    """Stands in for `PaddleOCR`/`LayoutDetection`: returns the dicts paddle returns."""

    def __init__(self, results: list[Any]) -> None:
        self.results = results
        self.calls = 0

    def predict(self, image: Any, **kwargs: Any) -> list[Any]:
        self.calls += 1
        return self.results


def _recognizer(results: list[Any]) -> PaddleRecognizer:
    return PaddleRecognizer(_Pipeline(results), Worker("test"))


async def test_the_recognizer_reads_boxes_scores_and_text_in_order() -> None:
    recognizer = _recognizer(
        [
            {
                "rec_texts": ["первая", "вторая"],
                "rec_scores": [0.9, 0.4],
                "rec_boxes": [[10, 20, 110, 40], [0, 50, 50, 70]],
            }
        ]
    )
    try:
        lines = await recognizer.recognize(_png())
    finally:
        await recognizer.aclose()

    assert [line.text for line in lines] == ["первая", "вторая"]
    assert [line.bbox for line in lines] == [(10.0, 20.0, 110.0, 40.0), (0.0, 50.0, 50.0, 70.0)]
    assert [line.confidence for line in lines] == [0.9, 0.4]


async def test_an_older_build_without_boxes_falls_back_to_the_polygon() -> None:
    """A 4-point polygon becomes its bounding box; dropping the line would lose real text."""
    recognizer = _recognizer(
        [
            {
                "rec_texts": ["строка"],
                "rec_scores": [0.75],
                "rec_polys": [[[5, 6], [45, 4], [46, 26], [6, 28]]],
            }
        ]
    )
    try:
        lines = await recognizer.recognize(_png())
    finally:
        await recognizer.aclose()

    assert [line.bbox for line in lines] == [(5.0, 4.0, 46.0, 28.0)]


async def test_a_line_with_no_geometry_at_all_is_dropped_not_guessed() -> None:
    recognizer = _recognizer([{"rec_texts": ["без рамки"], "rec_scores": [0.9]}])
    try:
        assert await recognizer.recognize(_png()) == ()
    finally:
        await recognizer.aclose()


async def test_a_missing_score_is_read_as_certain_not_as_zero() -> None:
    """Absent means "the build did not report", not "the model was unsure"."""
    recognizer = _recognizer([{"rec_texts": ["единственная"], "rec_boxes": [[0, 0, 10, 10]]}])
    try:
        lines = await recognizer.recognize(_png())
    finally:
        await recognizer.aclose()

    assert [line.confidence for line in lines] == [1.0]


async def test_a_failing_predict_is_an_ocr_failure_with_the_cause_attached() -> None:
    class Broken(_Pipeline):
        def predict(self, image: Any, **kwargs: Any) -> list[Any]:
            raise RuntimeError("gpu fell over")

    worker = Worker("test")
    recognizer = PaddleRecognizer(Broken([]), worker)
    try:
        with pytest.raises(OcrFailed, match="gpu fell over"):
            await recognizer.recognize(_png())
    finally:
        await recognizer.aclose()


async def test_a_closed_recognizer_refuses_work_instead_of_touching_paddle() -> None:
    recognizer = _recognizer([])
    await recognizer.aclose()
    with pytest.raises(ConfigError, match="closed"):
        await recognizer.recognize(_png())


async def test_the_layout_reader_keeps_reading_order_and_polygon_fallbacks() -> None:
    model = _Pipeline(
        [
            {
                "res": {
                    "boxes": [
                        {"label": "title", "score": 0.8, "coordinate": [0, 0, 100, 30]},
                        {
                            "label": "text",
                            "polygon_points": [[10, 40], [90, 38], [92, 60], [12, 62]],
                        },
                        {"label": "figure", "score": 0.6},
                    ]
                }
            }
        ]
    )
    worker = Worker("test")
    layout = PaddleLayout(model, worker)
    try:
        regions = await layout.analyze(_png())
    finally:
        await layout.aclose()

    # `order` is the model's own reading order; a box with no geometry is skipped, so the
    # remaining two keep their positions in the list, not a renumbered sequence.
    assert [(region.kind, region.order) for region in regions] == [("title", 0), ("text", 1)]
    assert regions[0].bbox == (0.0, 0.0, 100.0, 30.0)
    assert regions[1].bbox == (10.0, 38.0, 92.0, 62.0)
    assert [region.confidence for region in regions] == [0.8, 1.0]


async def test_a_result_object_is_unwrapped_through_its_json_attribute() -> None:
    """Some pipelines hand back an object with `.json` instead of a dict."""

    class Result:
        json: ClassVar[dict[str, Any]] = {
            "table_res_list": [{"pred_html": "<table><tr><td>7</td></tr></table>"}]
        }

    worker = Worker("test")
    parser = PaddleTableParser(_Pipeline([Result()]), worker)
    try:
        assert await parser.parse(_png()) == "<table><tr><td>7</td></tr></table>"
    finally:
        await parser.aclose()


async def test_a_table_html_wrapped_in_a_page_keeps_only_the_table() -> None:
    parser = PaddleTableParser(
        _Pipeline(
            [{"res": {"pred_html": "<html><body><table><tr><td>1</td></tr></table></body></html>"}}]
        ),
        Worker("test"),
    )
    try:
        assert await parser.parse(_png()) == "<table><tr><td>1</td></tr></table>"
    finally:
        await parser.aclose()


async def test_a_page_without_a_table_answers_none_rather_than_empty_markup() -> None:
    worker = Worker("test")
    parser = PaddleTableParser(_Pipeline([{"res": {"pred_html": "<p>просто текст</p>"}}]), worker)
    try:
        assert await parser.parse(_png()) is None
    finally:
        await parser.aclose()
