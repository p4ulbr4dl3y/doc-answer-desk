import { useMemo, useState } from 'react'

import type { Citation } from '@/api/types'
import { answerAsText, cleanSnippet, parseAnswer } from '@/lib/answer'
import type { AnswerPiece } from '@/lib/answer'
import { citationKey } from '@/lib/citation'
import { formatTime, pageLabel } from '@/lib/format'

import { Button } from './ui'

/** What a citation can say about its document without fetching the document itself. */
export type DocumentRef = { title: string | null; missing: boolean }

const GONE = 'Документ больше недоступен'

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
  return (
    <p className="prose-text">
      {pieces.map((piece, index) =>
        'text' in piece ? (
          <span key={index}>{piece.text}</span>
        ) : (
          // The anchor looks like a marker stroke on the sentence it supports: that is
          // what it is, and it is the only place the accent colour is allowed to appear.
          <button
            key={index}
            type="button"
            onClick={() => onCite(piece.cite)}
            aria-label={`Открыть источник ${piece.cite}`}
            className="marker relative mx-0.5 inline-flex min-h-6 min-w-6 -translate-y-px items-center justify-center align-baseline font-mono text-[11px] font-medium transition-shadow after:absolute after:-inset-2 after:content-[''] hover:shadow-[0_0_0_2px_rgb(25_26_20_/_0.18)]"
          >
            {piece.cite}
          </button>
        ),
      )}
    </p>
  )
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      // A blocked clipboard is not worth an error banner; the text is still selectable.
    }
  }

  return (
    <Button variant="ghost" size="sm" onClick={() => void copy()}>
      {copied ? 'Скопировано' : 'Скопировать'}
    </Button>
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
  const [showEvidence, setShowEvidence] = useState(parsed.body.length === 0)
  const cut = truncated ?? parsed.truncated

  const sources = citations.map(
    (citation, index) =>
      `${index + 1}. ${documentLabel(documents, citation.document_id)}, ${pageLabel(
        citation.page_from,
        citation.page_to,
      )}`,
  )
  const copyText = answerAsText(parsed, sources)

  function open(number: number) {
    const citation = citations[number - 1]
    if (citation) onSelect(citation)
  }

  return (
    // An answer is the page, not a card in a grid of cards: it sits on the paper with
    // only its own heading rule above it.
    <article className="max-w-[68ch]">
      <div className="flex items-baseline gap-2">
        <h2 className="rule-label">Ответ</h2>
        {ts ? (
          <span className="numeric font-mono text-[11px] text-ink-faint">{formatTime(ts)}</span>
        ) : null}
      </div>

      <div className="mt-2 border-t border-rule pt-3">
        {refused ? (
          <p className="mb-3 border border-rule bg-paper px-3 py-2 text-[13px] text-ink-soft">
            По этим документам ответа на вопрос нет.
          </p>
        ) : null}

        {parsed.body.length > 0 ? <AnswerText pieces={parsed.body} onCite={open} /> : null}

        {cut ? (
          <p className="mt-3 border border-marker bg-marker-soft px-3 py-2 text-[13px] leading-5 text-ink">
            Фрагмент документа был обрезан, поэтому ответ может быть неполным. Откройте источник,
            чтобы прочитать текст целиком.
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
                onClick={() => setShowEvidence((value) => !value)}
              >
                {showEvidence
                  ? 'Скрыть фрагменты'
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
                const label = ref?.title ?? (missing ? GONE : 'Документ')
                const body = (
                  <>
                    <span
                      className={`flex size-6 shrink-0 items-center justify-center rounded-[2px] border font-mono text-[11px] ${
                        missing ? 'border-rule text-ink-faint' : 'border-ink bg-ink text-sheet'
                      }`}
                    >
                      {index + 1}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span
                        className={`block truncate text-[13.5px] ${
                          missing ? 'text-ink-faint' : 'text-ink'
                        }`}
                      >
                        {label}
                      </span>
                      <span className="numeric block font-mono text-[11px] text-ink-faint">
                        {pageLabel(citation.page_from, citation.page_to)}
                      </span>
                    </span>
                  </>
                )
                return (
                  <li key={`${citation.chunk_id}-${index}`}>
                    {missing ? (
                      <div className="flex min-h-11 w-full items-center gap-3 px-1 py-1.5">
                        {body}
                      </div>
                    ) : (
                      <button
                        type="button"
                        data-citation-key={citationKey(citation)}
                        onClick={() => onSelect(citation)}
                        className="group relative flex min-h-11 w-full items-center gap-3 rounded-control px-1 py-1.5 text-left transition-colors duration-150 ease-out-quick hover:bg-marker-soft/60"
                      >
                        {body}
                        <span aria-hidden="true" className="text-ink-faint">
                          ›
                        </span>
                        <span className="pointer-events-none absolute bottom-full left-0 z-20 mb-1 hidden w-72 rounded-panel border border-rule-strong bg-sheet p-2 text-left shadow-pop group-hover:block group-focus-within:block">
                          <span className="block truncate text-[12px] font-medium text-ink">
                            {label}
                          </span>
                          <span className="numeric block font-mono text-[11px] text-ink-faint">
                            {pageLabel(citation.page_from, citation.page_to)}
                          </span>
                          <span className="mt-1 line-clamp-4 block whitespace-pre-wrap font-serif text-[13px] leading-5 text-ink-soft">
                            {cleanSnippet(citation.snippet)}
                          </span>
                        </span>
                      </button>
                    )}
                  </li>
                )
              })}
            </ol>
          </div>
        ) : null}

        <div className="mt-1 flex flex-wrap items-center justify-end">
          <CopyButton text={copyText} />
        </div>
      </div>
    </article>
  )
}
