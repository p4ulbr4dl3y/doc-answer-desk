"""The result-mapping helpers: model dicts in, geometry and table markup out."""

from __future__ import annotations

from typing import Any

from ocrrag_plugin_ocr_paddle.backend import (
    _box,
    _coordinate,
    _payload,
    _table_markup,
)


class _JsonResult:
    def __init__(self, payload: Any) -> None:
        self.json = payload


def test_payload_unwraps_the_res_key() -> None:
    assert _payload({"res": {"rec_texts": ["a"]}}) == {"rec_texts": ["a"]}


def test_payload_keeps_a_plain_dict() -> None:
    assert _payload({"rec_texts": ["a"]}) == {"rec_texts": ["a"]}


def test_payload_accepts_an_object_with_json() -> None:
    assert _payload(_JsonResult({"res": {"rec_texts": ["a"]}})) == {"rec_texts": ["a"]}


def test_payload_gives_an_empty_dict_for_anything_else() -> None:
    assert _payload(None) == {}
    assert _payload(_JsonResult("not a dict")) == {}
    assert _payload({"res": ["not a dict"]}) == {}


def test_coordinate_reads_four_floats() -> None:
    assert _coordinate({"coordinate": [1, 2, 30, 40]}) == (1.0, 2.0, 30.0, 40.0)


def test_coordinate_ignores_values_past_the_fourth() -> None:
    assert _coordinate({"coordinate": [1, 2, 3, 4, 5]}) == (1.0, 2.0, 3.0, 4.0)


def test_coordinate_falls_back_to_the_polygon() -> None:
    box = {"polygon_points": [[0, 10], [20, 0], [20, 10]]}
    assert _coordinate(box) == (0.0, 0.0, 20.0, 10.0)


def test_coordinate_rejects_a_non_dict_and_an_empty_box() -> None:
    assert _coordinate([[1, 2, 3, 4]]) is None
    assert _coordinate({}) is None
    assert _coordinate({"polygon_points": []}) is None


def test_box_prefers_the_rectangle() -> None:
    assert _box([[1, 2, 30, 40]], None, 0) == (1.0, 2.0, 30.0, 40.0)


def test_box_falls_back_to_the_polygon() -> None:
    polys = [[[0, 0], [10, 0], [10, 5], [0, 5]]]
    assert _box(None, polys, 0) == (0.0, 0.0, 10.0, 5.0)


def test_box_falls_back_when_the_rectangles_run_out() -> None:
    polys = [[[0, 0], [1, 1]], [[2, 2], [3, 3]]]
    assert _box([[1, 2, 3, 4]], polys, 1) == (2.0, 2.0, 3.0, 3.0)


def test_box_returns_none_past_the_end() -> None:
    assert _box(None, None, 0) is None
    assert _box([[1, 2, 3, 4]], None, 1) is None
    assert _box([[1, 2, 3, 4]], [[[0, 0], [1, 1]]], 2) is None


def test_table_markup_keeps_the_tables() -> None:
    html = "<html><table><tr><td>a</td></tr></table></html>"
    assert _table_markup(html) == "<table><tr><td>a</td></tr></table>"


def test_table_markup_joins_several_tables() -> None:
    html = "<table><tr><td>a</td></tr></table><table><tr><td>b</td></tr></table>"
    assert _table_markup(html) == (
        "<table><tr><td>a</td></tr></table>\n<table><tr><td>b</td></tr></table>"
    )


def test_table_markup_gives_none_without_a_table() -> None:
    assert _table_markup(None) is None
    assert _table_markup("<p>plain</p>") is None
