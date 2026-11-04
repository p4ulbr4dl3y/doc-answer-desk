import { Fragment, useMemo, useState } from 'react'

import type { Citation } from '@/api/types'
import { answerAsText, parseAnswer } from '@/lib/answer'
import type { AnswerPiece } from '@/lib/answer'
import { citationKey, citationUrl } from '@/lib/citation'
import { citedPageLabel, formatTime } from '@/lib/format'

import { CopyButton } from './CopyButton'
import { Button } from './ui'

/** What a citation can say about its document without fetching the document itself. */
export type DocumentRef = {
  title: string | null
  missing: boolean
  /** Page count, when the screen knows it; `1` means a page number adds nothing. */
  pages?: number
}

const GONE = 'Документ больше недоступен'

/** The one way this app says "this is the one you are looking at". */
const ACTIVE_ROW = 'border-marker bg-marker-soft/60'

/** A full stop or a comma that must not float away from the citation it follows. */
const PUNCTUATION = /^[.,;:!?…]+/

function documentLabel(documents: Map<string, DocumentRef>, documentId: string): string {
  const ref = documents.get(documentId)
  return ref?.title ?? (ref?.missing ? GONE : 'Документ')
}

function AnswerText({
  pieces,
  onCite,
}: {
  pieces: AnswerPiece[]
  onCite: (number: number) => void
}) {
  // A full stop after a citation belongs to the sentence, not to the margin. It is drawn
  // inside the anchor's own nowrap box, so it can never start a line alone and a reader
  // never meets "на странице 5 ⟦1⟧ ." with a stranded full stop underneath it.
  const { marks, trimmed } = useMemo(() => {
    const marks = new Map<number, string>()
    const trimmed = new Map<number, number>()
    pieces.forEach((piece, index) => {
      if ('text' in piece) return
      const next = pieces[index + 1]
      if (!next || !('text' in next)) return
      const match = next.text.match(PUNCTUATION)
      if (!match) return
      marks.set(index, match[0])
      trimmed.set(index + 1, match[0].length)
    })
    return { marks, trimmed }
  }, [pieces])

  // Citations that sit next to each other are one gesture, not two: "1 2" reads as a
  // pair, and two chips touching edge to edge read as one wide marker with a seam in it.
  const runs = useMemo(() => {
    const out: { at: number; cites: { cite: number; mark: string }[] }[] = []
    pieces.forEach((piece, index) => {
      if ('text' in piece) return
      const last = out.at(-1)
      const cite = { cite: piece.cite, mark: marks.get(index) ?? '' }
      if (last && last.at + last.cites.length === index) last.cites.push(cite)
      else out.push({ at: index, cites: [cite] })
    })
    return out
  }, [pieces, marks])

  const runAt = new Map(runs.map((run) => [run.at, run]))

  return (
    <p className="prose-text">
      {pieces.map((piece, index) => {
        if ('text' in piece) {
          const cut = trimmed.get(index) ?? 0
          return <span key={index}>{piece.text.slice(cut)}</span>
        }
        const run = runAt.get(index)
        if (!run) return null
        // The anchor looks like a marker stroke on the sentence it supports: that is
        // what it is, and it is the only place the accent colour is allowed to appear.
        return (
          <span key={index} className="cite-run whitespace-nowrap">
            {run.cites.map((item, position) => (
              <Fragment key={`${item.cite}-${position}`}>
                <button
                  type="button"
                  onClick={() => onCite(item.cite)}
                  aria-label={`Открыть источник ${item.cite}`}
                  className="cite"
                >
                  {item.cite}
                </button>
                {item.mark}
              </Fragment>
            ))}
          </span>
        )
      })}
    </p>
  )
}

/**
 * One source in the list. The row is the source's number, its name and the page it came
 * from, and it says when it is the one the panel is showing: the panel counts from the
 * answer, and a list that never admits to being open leaves the reader counting rows.
 *
 * The fragment itself is not previewed here. It lives in the panel, which is on the screen
 * at the same widths, keeps the reader's place and can be walked with a keyboard; a second
 * copy under the pointer was the same text, cut mid-word, only reachable by a mouse.
 */
function CitationRow({
  citation,
  index,
  label,
  page,
  missing,
  active,
  onSelect,
}: {
  citation: Citation
  index: number
  label: string
  page: string
  missing: boolean
  active: boolean
  onSelect: (citation: Citation) => void
}) {
  const body = (
    <>
      <span
        className={`flex size-6 shrink-0 items-center justify-center rounded-control border font-mono text-caption ${
          missing ? 'border-rule text-ink-faint' : 'border-ink bg-ink text-sheet'
        }`}
      >
        {index + 1}
      </span>
      <span className="min-w-0 flex-1">
        <span
          className={`block truncate text-small ${missing ? 'text-ink-faint' : 'text-ink'}`}
          title={label}
        >
          {label}
        </span>
        {page ? (
          <span className="numeric block font-mono text-caption text-ink-faint">{page}</span>
        ) : null}
      </span>
    </>
  )

  if (missing) {
    // A document that is gone is not "here now": the marker belongs to the source the
    // panel is showing, and a permanent tint on this row would say the opposite.
    return (
      <li>
        <div className="flex min-h-11 w-full items-center gap-3 px-1 py-1.5 text-ink-faint">
          {body}
        </div>
      </li>
    )
  }

  return (
    <li>
      <button
        type="button"
        data-citation-key={citationKey(citation)}
        aria-current={active ? 'true' : undefined}
        onClick={() => onSelect(citation)}
        className={`flex min-h-11 w-full items-center gap-3 rounded-control border-l-2 px-1 py-1.5 text-left transition-colors duration-150 ease-out-quick can-hover:bg-marker-soft/60 ${ // design-allow: R9 ADR-0064
          active ? ACTIVE_ROW : 'border-transparent'
        }`}
        title={label}
      >
        {body}
        <span aria-hidden="true" className="text-ink-faint">
          ›
        </span>
      </button>
    </li>
  )
}

/**
 * One answer, read top to bottom: the answer itself, then the sources behind it, and only
 * on request the quoted fragments it was built from. The answerer's `[chunk_id]` markers
 * and `(обрезано)` prefix are presentation debt and never reach the screen.
 */
export function Answer({
  text,
  citations,
  ts,
  documents,
  onSelect,
  activeKeys,
  truncated,
  refused,
}: {
  text: string
  citations: Citation[]
  ts?: string | null
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
  /** The sources the panel is showing, so the list can say which row it is. */
  activeKeys?: ReadonlySet<string>
  /** The answerer's own claim; the text regex is only a fallback for old sessions. */
  truncated?: boolean
  /** The answerer says the documents do not answer the question. */
  refused?: boolean
}) {
  const parsed = useMemo(() => parseAnswer(text, citations), [text, citations])
  // `null` means "nobody chose": the answer opens its quotes only when it has no summary
  // to show instead. A choice the reader made survives the stream rerendering the body.
  const [manual, setManual] = useState<boolean | null>(null)
  const showEvidence = manual ?? parsed.body.length === 0
  const cut = truncated ?? parsed.truncated

  /** "" for a one-page document: the page number is the whole document there. */
  const pageOf = (citation: Citation) =>
    citedPageLabel(citation, documents.get(citation.document_id)?.pages)

  const sources = citations.map((citation) => {
    const page = pageOf(citation)
    const name = documentLabel(documents, citation.document_id)
    const label = page ? `${name}, ${page}` : name
    // A copied answer has to stay checkable: every source carries the address of the
    // pages it was taken from, so the reader can open the fragment, not just its title.
    return documents.get(citation.document_id)?.missing
      ? label
      : `${label} — ${citationUrl(citation, window.location.origin)}`
  })
  const copyText = answerAsText(parsed, sources)

  function open(number: number) {
    const citation = citations[number - 1]
    if (citation) onSelect(citation)
  }

  return (
    // An answer is the page, not a card in a grid of cards: it sits on the paper with
    // only its own heading rule above it.
    <article>
      <div className="flex items-center gap-2">
        <h2 className="rule-label">Ответ</h2>
        {ts ? (
          <span className="numeric font-mono text-caption text-ink-faint">{formatTime(ts)}</span>
        ) : null}
        {/* The action sits with the answer it copies, not under its sources. */}
        <CopyButton
          text={copyText}
          idle="Скопировать ответ"
          done="Ответ скопирован"
          failed="Не удалось скопировать"
        />
      </div>

      <div className="mt-2 border-t border-rule pt-3">
        {refused ? (
          <p className="mb-3 border border-rule bg-paper px-3 py-2 text-small text-ink-soft">
            По этим документам ответа на вопрос нет.
          </p>
        ) : null}

        {parsed.body.length > 0 ? <AnswerText pieces={parsed.body} onCite={open} /> : null}

        {cut ? (
          <p className="mt-3 border border-azure/20 bg-azure-soft px-3 py-2 text-small leading-5 text-ink">
            Текст документа был обрезан, поэтому ответ может быть неполным. Откройте источник, чтобы
            прочитать страницу целиком.
          </p>
        ) : null}

        {parsed.evidence.length > 0 ? (
          parsed.body.length === 0 ? (
            // The answerer sometimes sends only the quoted fragment. There is no summary
            // to fold away, so the fragment is the answer and it stays open.
            <div className="mt-4">
              <ul className="space-y-3">
                {parsed.evidence.map((item, index) => (
                  <li key={index} className="border-l border-rule pl-3">
                    <AnswerText pieces={item.pieces} onCite={open} />
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <div className="mt-4">
              <Button
                variant="ghost"
                size="sm"
                aria-expanded={showEvidence}
                onClick={() => setManual(!showEvidence)}
              >
                {showEvidence
                  ? 'Скрыть цитаты'
                  : `На чём основан ответ (${parsed.evidence.length})`}
              </Button>
              {showEvidence ? (
                <ul className="mt-2 space-y-3">
                  {parsed.evidence.map((item, index) => (
                    <li key={index} className="border-l border-rule pl-3">
                      <AnswerText pieces={item.pieces} onCite={open} />
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          )
        ) : null}

        {citations.length > 0 ? (
          <div className="mt-4 border-t border-rule pt-3">
            <h3 className="rule-label">Источники</h3>
            <ol className="mt-1 divide-y divide-rule/70">
              {citations.map((citation, index) => {
                const ref = documents.get(citation.document_id)
                const missing = ref?.missing === true
                return (
                  <CitationRow
                    key={`${citation.chunk_id}-${index}`}
                    citation={citation}
                    index={index}
                    label={ref?.title ?? (missing ? GONE : 'Документ')}
                    page={pageOf(citation)}
                    missing={missing}
                    active={activeKeys?.has(citationKey(citation)) ?? false}
                    onSelect={onSelect}
                  />
                )
              })}
            </ol>
          </div>
        ) : null}
      </div>
    </article>
  )
}
