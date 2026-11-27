"""Lenient citation markers: what a model meant when it did not write a chunk id.

The strict parser in `citations.py` is the contract: a marker is a chunk id or it is
nothing. A small model that read the right fragment still writes `[23.2]` (a clause
number), `[id1, id2]` (two ids in one bracket), the document id, or no marker at all. This
module recovers the evidence it named without weakening the strict rule for answerers that
never opted in: exact ids stay the only resolution that cannot be wrong, and every other
route is anchored to text the model was actually shown.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Final

from ocrrag_core import Citation, Hit

from .citations import (
    FENCE_RE,
    MARKER_GROUP_RE,
    MD_LINK_RE,
    _without_markers,
    citation,
    citing_sentence,
    strip_citation_markers,
)

_MARKER_TOKEN_RE: Final = re.compile(r"[,;\s]+")
_CLAUSE_RE: Final = re.compile(r"\d+(?:\.\d+)+")
_HEX_ID_RE: Final = re.compile(r"^[0-9a-fA-F]{16}$")
_CLAUSE_LINE_TMPL: Final = r"(?m)^\s*{clause}(?:[.)]|\s|$)"


def marker_groups(text: str) -> list[str]:
    """Every bracket in prose, spaces included: what the model wrote as one marker.

    The strict `citation_markers` reads `[chunk_id]` and nothing else. A model that puts two
    ids in one bracket (`[id1, id2]`) or mixes an id with a clause number (`[id1; 28.3]`)
    wrote one address the parser could not see, so the answer looked uncited. This returns
    the raw contents of each bracket, markdown links and code fences excluded, normalized to
    single spaces; deciding what a part names is `resolve_citations_lenient`'s job.
    """
    prose = FENCE_RE.sub(" ", text)
    prose = MD_LINK_RE.sub(r"\1", prose)
    return [" ".join(group.split()) for group in MARKER_GROUP_RE.findall(prose)]


_ANSWER_CLAIM_CHARS: Final = 600


def resolve_citations_lenient(
    markers: Sequence[str],
    seen: Mapping[str, Hit],
    history: Mapping[str, Citation] | None = None,
    text: str | None = None,
) -> tuple[list[Citation], dict[str, tuple[str, ...]]]:
    """Best-effort resolution for a model that cites by meaning instead of by id.

    Exact ids are the fast path and stay the only automatic one. A marker that is not an id
    is split on commas, semicolons and spaces, and each part may name evidence three ways:

    - a clause number (`23.2`) - the highest-ranked chunk that has that number as its own
      line heading; the number is in the chunk, so the chunk is evidence the model saw;
    - a document id - the highest-ranked chunk of that document, because a document id is a
      real address the model read, one level coarser than a chunk;
    - another chunk id in the same bracket (`[id1, id2]`).

    A sixteen-hex token that matches neither a chunk nor a document stays unresolved: a
    near-miss hash is still an id nobody can open. Returns the citations in prose order,
    deduplicated, plus `marker -> chunk ids` for callers that want to rewrite the prose
    (`canonicalize_citation_markers`). The map holds only markers that resolved.
    """
    history = history or {}
    result: list[Citation] = []
    used: set[str] = set()
    resolved: dict[str, tuple[str, ...]] = {}

    for marker in markers:
        targets = _lenient_targets(marker, seen)
        named: list[str] = []
        for target in targets:
            hit = seen.get(target)
            if hit is None:
                continue
            named.append(target)
            if target in used:
                continue
            claim = citing_sentence(text, marker) if text else None
            if claim is None and text:
                # A citation listed beside the prose (a JSON `citations` field) has no
                # sentence of its own: the whole answer is what it supports. Without a claim
                # the window was the chunk's head, and the reader saw the paragraph before
                # the rule instead of the rule.
                claim = strip_citation_markers(text).strip()[:_ANSWER_CLAIM_CHARS] or None
            result.append(citation(hit, claim))
            used.add(target)
        if named:
            resolved[marker] = tuple(named)
        elif marker in history and marker not in used:
            result.append(history[marker])
            used.add(marker)
    return result, resolved


def _lenient_targets(marker: str, seen: Mapping[str, Hit]) -> tuple[str, ...]:
    """Chunk ids one bracket can name, in the order the bracket names them."""
    if marker in seen:
        return (marker,)
    targets: list[str] = []
    for raw in _MARKER_TOKEN_RE.split(marker):
        token = raw.strip(".,;:()[]«»")
        if not token or token in targets:
            continue
        direct = _clause_target(token, seen) or _document_target(token, seen)
        choice = token if token in seen else direct
        if choice is not None:
            targets.append(choice)
    return tuple(targets)


def _clause_target(token: str, seen: Mapping[str, Hit]) -> str | None:
    """The top-ranked chunk that carries `token` as a line heading, if any."""
    if not _CLAUSE_RE.fullmatch(token):
        return None
    pattern = re.compile(_CLAUSE_LINE_TMPL.format(clause=re.escape(token)))
    for chunk_id, hit in seen.items():
        if pattern.search(hit.chunk.text):
            return chunk_id
    return None


def _document_target(token: str, seen: Mapping[str, Hit]) -> str | None:
    """The top-ranked chunk of the document `token` names, if it names one."""
    if not _HEX_ID_RE.fullmatch(token):
        return None
    for chunk_id, hit in seen.items():
        if hit.chunk.document_id.lower() == token.lower():
            return chunk_id
    return None


def canonicalize_citation_markers(
    text: str,
    resolved: Mapping[str, Sequence[str]],
) -> str:
    """Rewrite lenient brackets into real `[chunk_id]` tokens, drop unresolvable ids.

    This is the one place a marker is rewritten into another id, and only because the model
    meant a chunk it was shown: the caller resolved the bracket with
    `resolve_citations_lenient`, so the target is evidence, not a guess. A bracket that
    resolved to several chunks becomes several tokens, each openable on its own. Brackets
    that only look like a marker (`[2024]`, `a[i]`) stay as written; ones shaped like an id
    or a clause number but naming nothing the model saw are removed, the way
    `normalize_citations_in_text` removes a dangling hash.
    """

    def _replacement(group: str) -> str | None:
        raw = " ".join(group.split())
        ids = resolved.get(raw)
        if ids:
            return " ".join(f"[{chunk_id}]" for chunk_id in ids)
        parts = [part.strip(".,;:()[]«»") for part in _MARKER_TOKEN_RE.split(raw)]
        if any(_marker_shaped(part) for part in parts):
            return None
        return f"[{group}]"

    kept: list[str] = []
    position = 0
    for fence in FENCE_RE.finditer(text):
        kept.append(_canonicalize_prose(text[position : fence.start()], _replacement))
        kept.append(fence.group(0))
        position = fence.end()
    kept.append(_canonicalize_prose(text[position:], _replacement))
    return "".join(kept).strip()


def _canonicalize_prose(
    prose: str,
    replace: Callable[[str], str | None],
) -> str:
    """Prose with each bracket replaced by `replace`, seams closed like `_unmark`."""
    segments: list[str | None] = []
    position = 0
    for match in MARKER_GROUP_RE.finditer(prose):
        # A markdown link's text is not a citation: leave `[text](url)` for the renderer.
        if match.end() < len(prose) and prose[match.end()] == "(":
            continue
        segments.append(prose[position : match.start()])
        position = match.end()
        segments.append(replace(match.group(1)))
    segments.append(prose[position:])
    joined = _without_markers(segments)
    joined = re.sub(r"[ \t]+([.,;:!?»”)\]])", r"\1", joined)
    joined = re.sub(r"[ \t]+(?=\n|$)", "", joined)
    return re.sub(r"[ \t]{2,}", " ", joined)


def _marker_shaped(token: str) -> bool:
    return bool(
        _HEX_ID_RE.fullmatch(token)
        or _CLAUSE_RE.fullmatch(token)
        or re.fullmatch(r"[cC]\d+", token)
    )
