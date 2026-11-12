"""`FidelityReport` attr keys must stay inside `PROVENANCE_ATTRS` (ADR-0088).

The office extractors write provenance and explicit loss counters into
`Document.attrs`; the corpus reader treats `PROVENANCE_ATTRS` as pipeline-owned
labels. A new counter that is not listed there would leak into user tags and
facets, so the list and the report must move together. The report source is read
as text (like `scripts/export_wire_vocab.py` does): `services` must not import
the extractor runtime.
"""

from __future__ import annotations

import ast
from pathlib import Path

from ocrrag_services.policy import PROVENANCE_ATTRS

Fidelity = (
    Path(__file__).resolve().parents[2]
    / "packages"
    / "lib-office"
    / "src"
    / "ocrrag_lib_office"
    / "fidelity.py"
)


def _report_attr_keys() -> set[str]:
    tree = ast.parse(Fidelity.read_text(encoding="utf-8"))
    report = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "FidelityReport"
    )
    to_attrs = next(
        node
        for node in report.body
        if isinstance(node, ast.FunctionDef) and node.name == "to_attrs"
    )
    keys: set[str] = set()
    for node in ast.walk(to_attrs):
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "attrs"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            keys.add(node.slice.value)
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "counters"
        ):
            for child in ast.walk(node.value):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    keys.add(child.value)
    assert keys, "no attr keys found in FidelityReport.to_attrs"
    return keys


def test_every_reported_counter_is_declared_provenance() -> None:
    assert _report_attr_keys() <= set(PROVENANCE_ATTRS)
