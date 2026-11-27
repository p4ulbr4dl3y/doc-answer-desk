import { useMemo } from 'react'

import type { Citation } from '@/api/types'
import type { TableLayoutMeta, TableRow } from '@/lib/document'
import { highlight } from '@/lib/document'
import { evidenceOverlap, markTerms, segmentsFromSpans } from '@/lib/evidence'
import { pageLabel } from '@/lib/format'
import { tidyPassage } from '@/lib/snippet'

import { TablePreview } from './TablePreview'

/**
 * One source, read without losing the answer that cited it: the quoted passage, and one
 * way to the page it came from. The page itself belongs to the document screen, which is
 * built to show a page; a copy of it inside a dock competed with that screen and made
 * every source look like a place to stay.
 */
export function CitationPanel({
  citation,
  text,
  rows,
  tableMeta,
  index,
  total,
  gone,
  question,
  claim,
}: {
  citation: Citation
  text: string
  /** The window as rows, when the citation's fragment is a table (ADR-0118). */
  rows: readonly TableRow[]
  tableMeta?: TableLayoutMeta | undefined
  /** The number of the window's first row in the table: 0 starts at the beginning. */
  index: number
  /** How many rows the whole table has, when the server knows. */
  total: number | undefined
  gone: boolean
  question: string
  claim: string | undefined
}) {
  const pageRange = pageLabel(citation.page_from, citation.page_to)
  const serverEvidence =
    citation.evidence_trivial ||
    citation.evidence_empty ||
    (citation.evidence_spans?.length ?? 0) > 0 ||
    (citation.evidence_terms?.length ?? 0) > 0
  // Prefer server-computed evidence spans/terms when present; fall back to client overlap
  // only for minimal fixtures that omit server evidence fields.
  const overlap = useMemo(
    () => (claim && !serverEvidence ? evidenceOverlap(claim, text) : null),
    [claim, serverEvidence, text],
  )
  const evidenceEmpty = citation.evidence_empty || Boolean(overlap?.empty)
  const passage = useMemo(() => {
    if (!claim) {
      if ((citation.highlight_terms?.length ?? 0) > 0) {
        return markTerms(text, citation.highlight_terms)
      }
      return highlight(text, question)
    }
    if (citation.evidence_trivial || citation.evidence_empty) {
      return [{ text, hit: false }]
    }
    if ((citation.evidence_spans?.length ?? 0) > 0 && text === citation.snippet_plain) {
      return segmentsFromSpans(text, citation.evidence_spans)
    }
    if ((citation.evidence_terms?.length ?? 0) > 0) {
      return markTerms(text, citation.evidence_terms)
    }
    if (!overlap || overlap.trivial || overlap.empty) return [{ text, hit: false }]
    return overlap.segments
  }, [claim, citation, overlap, text, question])
  // The store keeps a fragment, not the page: a quote that stops mid-sentence is not the
  // source running out, and a reader who thinks it is will not go looking for the rest.
  // `snippetText` finishes every such quote with `…`, so the test is on what the server kept.
  // A snippet cut around a sentence carries the ellipsis on the side it was cut: an ellipsis
  // anywhere is the fragment admitting it is one, even when the sentence it ends on is whole.
  const stored = tidyPassage(citation.snippet)
  const trimmed = stored.trim()
  const cut = trimmed.length > 0 && (/^(…|\.\.\.)/u.test(trimmed) || !/[.!?…»)]$/u.test(trimmed))

  return (
    <div className="space-y-4">
      <section>
        {/* What was said, above what the page says. Two left rules, two voices: the grey
            one is the answer's own sentence, the marker one is the document. A reader
            compares them here instead of scrolling up to find the claim again. */}
        {claim ? (
          <blockquote className="mb-3 border-l-2 border-rule pl-3 text-small leading-5 text-ink-soft">
            {claim}
          </blockquote>
        ) : null}

        {/* The table first, then what the text says around it: the grid is the evidence, and
            the quote below it carries the heading and the prose the window also held. A
            fragment drawn from rows alone still gets the grid — `rows` is empty only when the
            server sent no window (an old citation, prose, a table it did not split). */}
        {rows.length > 0 ? (
          <div className="mb-3 border-l-2 border-marker pl-3">
            {/* `index`/`total` from the window: without them a tail of the table passes itself
                off as the whole estimate. */}
            <TablePreview
              rows={rows}
              meta={tableMeta}
              query={question}
              index={index}
              total={total}
            />
          </div>
        ) : null}

        {/* The quoted passage is the evidence, so it carries the accent: the source is
            already named above, and a row of controls over the quote only delayed it. A
            window that was only rows has no quote left to print, and an empty accent rule
            would say the document said nothing there. */}
        {text ? (
          <blockquote className="border-l-2 border-marker pl-3">
            {/* The sheet is as wide as the phone and, on a tablet, as wide as the viewport:
              the quote keeps the reading measure it shares with the answer. */}
            <p className="max-w-measure whitespace-pre-wrap break-words font-serif text-read text-ink [hyphens:auto]">
              {passage.map((segment, index) =>
                segment.hit ? (
                  // The highlighter is the product's own mark for "this is the text that
                  // answered": the same sweep a hit in a list gets, not a colour of its own.
                  <mark key={index} className="highlight text-ink">
                    {segment.text}
                  </mark>
                ) : (
                  <span key={index}>{segment.text}</span>
                ),
              )}
            </p>
          </blockquote>
        ) : null}

        {/* Silence would read as a broken highlighter; the panel says what it found.
            An untrimmed fragment with no shared word says the claim is nowhere in the
            passage. A trimmed one says nothing of the kind: the words may be in the part
            that was cut, and "no matches" would then be the panel's guess, not its find. */}
        {evidenceEmpty && claim ? (
          <p className="mt-2 text-caption leading-5 text-ink-faint">
            {cut
              ? 'Фрагмент обрезан — сверьте по смыслу.'
              : 'Совпадений по словам нет — сверьте по смыслу.'}
          </p>
        ) : null}

        {gone ? (
          <p className="mt-2 text-caption leading-5 text-ink-faint">
            Документа больше нет ({pageRange}) — фрагмент сохранён вместе с ответом.
          </p>
        ) : null}

        {/* A quote that stops mid-sentence already ends with `…`, and the link below already
            leads to the rest: saying "this is a fragment" a third time, on every source,
            costs a line of the panel's evidence. It stays for a reader who cannot see that
            the ellipsis and the link are saying it. */}
        {cut && !gone ? (
          <p className="sr-only">Цитата сохранена обрывком — целиком в документе.</p>
        ) : null}
      </section>
    </div>
  )
}
