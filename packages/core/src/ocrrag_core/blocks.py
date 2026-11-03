"""Which kind of block a running line turns out to be.

An OCR model labels a block by where it stands on the page: a line above the text is a
`header`, whatever it says. On a document whose page numbers live in the header, that label
is right about the position and wrong about the meaning — the line holds «51» and nothing
else. A reader that trusts the label drops the line as furniture and then reports that the
document has no page numbers, which is the opposite of what the OCR found.

So the label is refined against the text the model already produced: nothing is invented,
and a header that really is a running head stays a header. The rule is deliberately narrow —
a number, and only on a running line — because a `text` block that happens to be «12» is a
value in the document, not a page's address.
"""

from __future__ import annotations

import re
from typing import Final

from .types import Block, BlockType, Document, Page

# A page number is counted in pages, not in digits: four is enough for any document this
# project will see, and «12000» is a quantity, not a page's address.
PAGE_NUMBER_MAX_DIGITS: Final = 4

_PAGE_NUMBER: Final = re.compile(rf"^\d{{1,{PAGE_NUMBER_MAX_DIGITS}}}$")

# The kinds that are a line of chrome rather than a line of the document. Only a running
# line can turn out to be the page's number: a paragraph never is, however numeric.
_RUNNING_KINDS: Final = frozenset({"header", "footer"})


def refine_type(kind: BlockType, text: str) -> BlockType:
    """`kind`, corrected when the text itself says otherwise.

    Pure, and the one place the rule lives: the ingest path and the read path both call it,
    so a document written before the rule existed reads the same as one written after it.
    """
    if kind in _RUNNING_KINDS and _PAGE_NUMBER.match(text.strip()):
        return "page_number"
    return kind


def refine_types(document: Document) -> Document:
    """The same document with every block's kind refined.

    Returns the document itself when there is nothing to refine: a re-read of a whole
    corpus should not churn objects that are already right.
    """
    changed = False
    pages: list[Page] = []
    for page in document.pages:
        blocks = tuple(_refined(block) for block in page.blocks)
        if any(new is not old for new, old in zip(blocks, page.blocks, strict=True)):
            changed = True
            pages.append(page.model_copy(update={"blocks": blocks}))
        else:
            pages.append(page)
    if not changed:
        return document
    return document.model_copy(update={"pages": tuple(pages)})


def _refined(block: Block) -> Block:
    """The block, relabelled only when the refinement changes it."""
    kind = refine_type(block.type, block.text)
    if kind == block.type:
        return block
    return block.model_copy(update={"type": kind})
