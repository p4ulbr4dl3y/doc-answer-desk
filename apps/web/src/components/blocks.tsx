import type { Block } from '@/lib/document'
import { NOTE_CHARS } from '@/lib/document'
import { charsLabel } from '@/lib/format'

import { DocumentTable } from './DocumentTable'
import { Text } from './Marker'

/** A scanned page, read as a page: headings, paragraphs and real tables. */
export function TextBlocks({
  blocks,
  query,
  onEditBlock,
}: {
  blocks: Block[]
  query: string
  onEditBlock?: (blockId: string) => void
}) {
  return (
    // The sheet is wider than a comfortable line; the text sits in its own measure.
    // Spacing is per block because a wrapped line is not a new paragraph: the page's own
    // whitespace said which blocks are consecutive lines, and those keep their line pitch.
    <div className="mx-auto w-full max-w-measure">
      {blocks.map((block, index) => {
        const gap = index === 0 || block.tight ? 'mt-0' : 'mt-3'
        const canEdit = Boolean(onEditBlock && block.id)

        if (block.kind === 'heading') {
          return (
            <div key={index} className="group/block relative mt-5 first:mt-0">
              {/* The page's blocks are the second level of the document, not the third: the
                 screen's own `h1` is the document's name, and `h3` under it skipped a level —
                 a screen reader reading the outline heard a document that starts at the third
                 rank of heading for no reason it could see. */}
              <h2
                id={block.id ? `block-${block.id}` : undefined}
                data-block-id={block.id}
                className="scroll-mt-28 font-serif text-title tracking-[-0.01em] text-ink" // design-allow: R3 ADR-0038
              >
                <Text value={block.text} query={query} />
              </h2>
              {canEdit ? (
                <button
                  type="button"
                  onClick={() => onEditBlock!(block.id!)}
                  title="Править заголовок"
                  aria-label="Править заголовок"
                  className="rule-label absolute -top-1.5 right-0 hidden rounded-control px-1 text-ink-faint transition-[background-color,color,opacity] duration-150 ease-out-quick can-hover:bg-rule/60 can-hover:text-ink focus-visible:bg-rule/60 focus-visible:text-ink hoverable:opacity-0 group-hover/block:opacity-100 group-focus-within/block:opacity-100 md:inline-flex"
                >
                  Правка
                </button>
              ) : null}
            </div>
          )
        }
        if (block.kind === 'table') {
          return (
            <div
              key={index}
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
              className={`mt-4 first:mt-0 ${gap === 'mt-0' ? 'mt-0' : ''}`}
            >
              <DocumentTable rows={block.rows} query={query} />
            </div>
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
            <div key={index} className={`group/block relative ${gap}`}>
              <details
                id={block.id ? `block-${block.id}` : undefined}
                data-block-id={block.id}
                open={hit}
                className="group scroll-mt-28"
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
              {canEdit ? (
                <button
                  type="button"
                  onClick={() => onEditBlock!(block.id!)}
                  title="Править примечание"
                  aria-label="Править примечание"
                  className="rule-label absolute -top-1.5 right-0 hidden rounded-control px-1 text-ink-faint transition-[background-color,color,opacity] duration-150 ease-out-quick can-hover:bg-rule/60 can-hover:text-ink focus-visible:bg-rule/60 focus-visible:text-ink hoverable:opacity-0 group-hover/block:opacity-100 group-focus-within/block:opacity-100 md:inline-flex"
                >
                  Правка
                </button>
              ) : null}
            </div>
          )
        }
        return (
          <div key={index} className={`group/block relative ${gap}`}>
            <p
              id={block.id ? `block-${block.id}` : undefined}
              data-block-id={block.id}
              className="prose-text scroll-mt-28 break-words"
            >
              <Text value={block.text} query={query} />
            </p>
            {canEdit ? (
              <button
                type="button"
                onClick={() => onEditBlock!(block.id!)}
                title="Править абзац"
                aria-label="Править абзац"
                className="rule-label absolute -top-1.5 right-0 hidden rounded-control px-1 text-ink-faint transition-[background-color,color,opacity] duration-150 ease-out-quick can-hover:bg-rule/60 can-hover:text-ink focus-visible:bg-rule/60 focus-visible:text-ink hoverable:opacity-0 group-hover/block:opacity-100 group-focus-within/block:opacity-100 md:inline-flex"
              >
                Правка
              </button>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}
