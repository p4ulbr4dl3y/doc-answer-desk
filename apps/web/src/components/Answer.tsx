import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import type { Citation } from '@/api/types'
import { answerAsText, parseAnswer, snippetText } from '@/lib/answer'
import type { AnswerPiece } from '@/lib/answer'
import { citationKey, citationUrl } from '@/lib/citation'
import { copyText } from '@/lib/clipboard'
import { citedPageLabel, formatTime } from '@/lib/format'

import { Button } from './ui'

/** What a citation can say about its document without fetching the document itself. */
export type DocumentRef = {
  title: string | null
  missing: boolean
  /** Page count, when the screen knows it; `1` means a page number adds nothing. */
  pages?: number
}

const GONE = 'Документ больше недоступен'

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
 * The copy action belongs to the answer, not to its sources: it sits in the answer's own
 * header, where the reader looks for "what can I do with this". An icon keeps the row
 * quiet; the check mark and the red caption are the feedback.
 */
function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')

  async function copy() {
    const copied = await copyText(text)
    setState(copied ? 'copied' : 'failed')
    window.setTimeout(() => setState('idle'), copied ? 1600 : 3200)
  }

  const label =
    state === 'copied'
      ? 'Ответ скопирован'
      : state === 'failed'
        ? 'Не удалось скопировать'
        : 'Скопировать ответ'

  return (
    <>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={label}
        title={label}
        className={`relative ml-auto flex shrink-0 items-center justify-center rounded-control transition-colors can-hover:bg-rule/60 can-hover:text-ink after:absolute after:-inset-2 after:content-[''] ${
          state === 'failed'
            ? 'h-8 gap-1 px-2 text-caption font-medium text-rust'
            : 'size-8 text-ink-faint'
        }`}
      >
        {state === 'failed' ? (
          'Не скопировалось'
        ) : state === 'copied' ? (
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-4 text-jade"
          >
            <path d="m5 12 4.5 4.5L19 7" />
          </svg>
        ) : (
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-4"
          >
            <rect x="9" y="9" width="11" height="11" rx="1.5" />
            <path d="M15 5.5A1.5 1.5 0 0 0 13.5 4h-8A1.5 1.5 0 0 0 4 5.5v8A1.5 1.5 0 0 0 5.5 15" />
          </svg>
        )}
      </button>
      {/* A copy that did not happen must say so to a reader who cannot see the icon. */}
      <span role="status" className="sr-only">
        {state === 'failed'
          ? 'Не удалось скопировать. Выделите текст вручную.'
          : state === 'copied'
            ? 'Ответ скопирован.'
            : ''}
      </span>
    </>
  )
}

/** The clear space a preview keeps between itself and the edge of the screen. */
const PREVIEW_GAP = 8

/**
 * One source in the list. Its preview floats against the viewport rather than the row: a
 * row near the top of the screen used to push its own preview off the screen, and the chat
 * column clipped whatever left its box. A touch screen gets no preview at all, because a
 * tap there means "open the source", not "peek at it".
 */
function CitationRow({
  citation,
  index,
  label,
  page,
  missing,
  onSelect,
}: {
  citation: Citation
  index: number
  label: string
  page: string
  missing: boolean
  onSelect: (citation: Citation) => void
}) {
  const [anchor, setAnchor] = useState<{ top: number; bottom: number; left: number } | null>(null)
  const [placed, setPlaced] = useState<{ top: number; left: number; width: number } | null>(null)
  const rowRef = useRef<HTMLButtonElement>(null)
  const previewRef = useRef<HTMLDivElement>(null)

  const hide = useCallback(() => {
    setAnchor(null)
    setPlaced(null)
  }, [])

  const show = useCallback(() => {
    const row = rowRef.current
    if (!row || !window.matchMedia('(hover: hover) and (min-width: 64rem)').matches) return
    const rect = row.getBoundingClientRect()
    setPlaced(null)
    setAnchor({ top: rect.top, bottom: rect.bottom, left: rect.left })
  }, [])

  // The preview is measured once it is in the document, then pinned: above the row when
  // there is room, below it when the row sits near the top, never past the side edges and
  // never over the sticky header - a card that covers the navigation reads as a bug.
  useLayoutEffect(() => {
    const box = previewRef.current
    if (!anchor || !box) return
    const header = document.querySelector<HTMLElement>('[data-app-header="true"]')
    const headerBottom = header ? header.getBoundingClientRect().bottom : 0
    const topLimit = Math.max(PREVIEW_GAP, headerBottom + PREVIEW_GAP)
    const width = Math.min(288, window.innerWidth - PREVIEW_GAP * 2)
    const height = box.offsetHeight
    const above = anchor.top - PREVIEW_GAP - height
    const top =
      above >= topLimit
        ? above
        : Math.min(anchor.bottom + PREVIEW_GAP, window.innerHeight - PREVIEW_GAP - height)
    const left = Math.min(
      Math.max(PREVIEW_GAP, anchor.left),
      window.innerWidth - width - PREVIEW_GAP,
    )
    setPlaced({ top, left, width })
  }, [anchor])

  // A preview pinned to the viewport cannot follow its row, so any scroll dismisses it.
  useEffect(() => {
    if (!anchor) return
    window.addEventListener('scroll', hide, { capture: true, passive: true })
    window.addEventListener('resize', hide)
    return () => {
      window.removeEventListener('scroll', hide, { capture: true })
      window.removeEventListener('resize', hide)
    }
  }, [anchor, hide])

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
        <span className={`block truncate text-small ${missing ? 'text-ink-faint' : 'text-ink'}`}>
          {label}
        </span>
        {page ? (
          <span className="numeric block font-mono text-caption text-ink-faint">{page}</span>
        ) : null}
      </span>
    </>
  )

  if (missing) {
    return (
      <li>
        <div className="flex min-h-11 w-full items-center gap-3 px-1 py-1.5">{body}</div>
      </li>
    )
  }

  return (
    <li>
      <button
        ref={rowRef}
        type="button"
        data-citation-key={citationKey(citation)}
        onClick={() => onSelect(citation)}
        onPointerEnter={show}
        onPointerLeave={hide}
        onFocus={show}
        onBlur={hide}
        className="flex min-h-11 w-full items-center gap-3 rounded-control px-1 py-1.5 text-left transition-colors duration-150 ease-out-quick can-hover:bg-marker-soft/60"
        title={label}
      >
        {body}
        <span aria-hidden="true" className="text-ink-faint">
          ›
        </span>
      </button>
      {anchor
        ? createPortal(
            <div
              ref={previewRef}
              aria-hidden="true"
              className="pointer-events-none fixed z-50 rounded-panel border border-rule-strong bg-sheet p-2 text-left shadow-pop"
              style={{
                top: placed?.top ?? 0,
                left: placed?.left ?? 0,
                width: placed?.width ?? 288,
                visibility: placed ? 'visible' : 'hidden',
              }}
            >
              <span className="block truncate text-caption font-medium text-ink">{label}</span>
              {page ? (
                <span className="numeric block font-mono text-caption text-ink-faint">{page}</span>
              ) : null}
              <span className="mt-1 line-clamp-4 whitespace-normal font-serif text-small leading-5 text-ink-soft">
                {snippetText(citation.snippet)}
              </span>
            </div>,
            document.body,
          )
        : null}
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
  truncated,
  refused,
}: {
  text: string
  citations: Citation[]
  ts?: string | null
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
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
        <CopyButton text={copyText} />
      </div>

      <div className="mt-2 border-t border-rule pt-3">
        {refused ? (
          <p className="mb-3 border border-rule bg-paper px-3 py-2 text-small text-ink-soft">
            По этим документам ответа на вопрос нет.
          </p>
        ) : null}

        {parsed.body.length > 0 ? <AnswerText pieces={parsed.body} onCite={open} /> : null}

        {cut ? (
          <p className="mt-3 border border-marker bg-marker-soft px-3 py-2 text-small leading-5 text-ink">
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
