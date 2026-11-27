import type { Block } from '@/lib/document'
import { NOTE_CHARS, blockIds } from '@/lib/document'
import { charsLabel } from '@/lib/format'

import { DocumentTable } from './DocumentTable'
import { Text } from './Marker'

/** A block a citation was built from: marked, not tinted like a search hit. */
const CITED = 'cited-block'

/**
 * A scanned page, read as a page: headings, paragraphs and real tables.
 *
 * `activeBlockIds` is the citation the reader arrived on — the blocks the quoted fragment
 * was cut from. They carry a wash and a margin rule for as long as the page is open, so the
 * passage is found rather than searched for by eye.
 */
export function TextBlocks({
  blocks,
  query,
  activeBlockIds,
}: {
  blocks: Block[]
  query: string
  activeBlockIds?: readonly string[]
}) {
  const cited = activeBlockIds && activeBlockIds.length > 0 ? new Set(activeBlockIds) : null
  const mark = (block: Block) => (block.id && cited?.has(block.id) ? CITED : undefined)
  // One block can hold several tables, and every table of it drew under the block's own id:
  // two elements with `id="block-7"` on a page, and a citation that names block 7 scrolled
  // to whichever came first. `blockIds` keeps the first copy's id as it is and numbers the
  // rest, so the address a citation carries still finds its block (ADR-0098).
  const ids = blockIds(blocks)
  return (
    // The sheet is wider than a comfortable line; the text sits in its own measure.
    // Spacing is per block because a wrapped line is not a new paragraph: the page's own
    // whitespace said which blocks are consecutive lines, and those keep their line pitch.
    <div className="mx-auto w-full max-w-measure">
      {blocks.map((block, index) => {
        const gap = index === 0 || block.tight ? 'mt-0' : 'mt-3'
        const blockId = ids[index] ?? ''

        if (block.kind === 'heading') {
          return (
            /* The page's blocks are the second level of the document, not the third: the
               screen's own `h1` is the document's name, and `h3` under it skipped a level —
               a screen reader reading the outline heard a document that starts at the third
               rank of heading for no reason it could see. */
            <h2
              key={index}
              id={blockId ? `block-${blockId}` : undefined}
              data-block-id={block.id}
              className={`mt-5 scroll-mt-28 font-serif text-title tracking-[-0.01em] text-ink first:mt-0 ${mark(block) ?? ''}`} // design-allow: R3 ADR-0038
            >
              <Text value={block.text} query={query} />
            </h2>
          )
        }
        if (block.kind === 'table') {
          return (
            // A table is not read at the measure a sentence is: it needs the width its
            // columns need, which is why it leaves the reading column for the sheet's own
            // width on a screen that has room (ADR-0099). The heading and the paragraph
            // around it stay in the measure.
            <div
              key={index}
              id={blockId ? `block-${blockId}` : undefined}
              data-block-id={block.id}
              className={`max-w-none first:mt-0 ${gap === 'mt-0' ? 'mt-0' : 'mt-4'} ${mark(block) ?? ''}`}
            >
              {/* The table carries its own address: a search that lands inside it scrolls
                  to `block-<id>`, and the table opens the row that was found. The wrapper
                  above already carries `id="block-<id>"` - the first table of a block is
                  the one that keeps it (ADR-0098) - so the table itself only needs the name
                  for its rows. */}
              <DocumentTable
                rows={block.rows}
                meta={block.tableMeta}
                query={query}
                anchor={blockId}
              />
            </div>
          )
        }
        if (block.kind === 'code') {
          return (
            <pre
              key={index}
              id={blockId ? `block-${blockId}` : undefined}
              data-block-id={block.id}
              className={`mt-3 overflow-x-auto rounded-control border border-rule bg-paper px-3 py-2 font-mono text-small text-ink scroll-mt-28 first:mt-0 ${mark(block) ?? ''}`}
            >
              <code>
                <Text value={block.text} query={query} />
              </code>
            </pre>
          )
        }
        if (block.kind === 'note' && block.text.length > NOTE_CHARS) {
          // A note longer than `NOTE_CHARS` is offered rather than printed: one footnote of
          // the Constitution lists every publication date its article was amended in, and as
          // a paragraph it made its page eleven screens tall. It opens itself when the
          // reader's search found something inside it — a mark inside a closed disclosure is
          // a hit the page cannot show.
          const hit =
            query.trim().length > 0 && block.text.toLowerCase().includes(query.trim().toLowerCase())
          return (
            <details
              key={index}
              id={blockId ? `block-${blockId}` : undefined}
              data-block-id={block.id}
              open={hit}
              className={`group scroll-mt-28 ${gap} ${mark(block) ?? ''}`}
            >
              <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 text-caption text-ink-soft md:min-h-9">
                <span
                  aria-hidden="true"
                  className="text-ink-faint transition-transform duration-150 ease-out-quick group-open:rotate-90"
                >
                  ›
                </span>
                Примечание
                <span className="text-ink-faint">· {charsLabel(block.text.length)}</span>
              </summary>
              <p className="prose-text mt-2 break-words">
                <Text value={block.text} query={query} />
              </p>
            </details>
          )
        }
        return (
          <p
            key={index}
            id={blockId ? `block-${blockId}` : undefined}
            data-block-id={block.id}
            className={`prose-text scroll-mt-28 break-words ${gap} ${mark(block) ?? ''}`}
          >
            <Text value={block.text} query={query} />
          </p>
        )
      })}
    </div>
  )
}
