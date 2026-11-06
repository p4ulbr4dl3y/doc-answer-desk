"""Argument shapes two commands share: the retrieval filter, and nothing else."""

from __future__ import annotations

import argparse

from ocrrag_core import StoreFilter
from ocrrag_services import parse_attr_pair


def store_filter(args: argparse.Namespace) -> StoreFilter | None:
    """`--document`/`--attr` as the store's filter, validated where the server does it."""
    document_ids = tuple(args.document)
    attrs = dict(parse_attr_pair(raw) for raw in args.attr)
    if not document_ids and not attrs:
        return None
    return StoreFilter(document_ids=document_ids, attrs=attrs)


__all__ = ["store_filter"]
