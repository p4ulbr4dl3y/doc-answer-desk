import { useMemo, useState } from 'react'

import type { Citation } from '@/api/types'
import { answerAsText, parseAnswer } from '@/lib/answer'
import type { AnswerPiece } from '@/lib/answer'
import { formatTime, pageLabel } from '@/lib/format'

import { Button } from './ui'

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
          <button
            key={index}
            type="button"
            onClick={() => onCite(piece.cite)}
            aria-label={`Открыть источник ${piece.cite}`}
            className="mx-0.5 inline-flex min-h-6 min-w-6 -translate-y-1 items-center justify-center rounded bg-neutral-100 px-1 align-baseline text-[11px] font-semibold text-sky-900 transition-colors hover:bg-sky-100 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-neutral-900"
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
  titles,
  onSelect,
}: {
  text: string
  citations: Citation[]
  ts?: string | null
  titles: Map<string, string>
  onSelect: (citation: Citation) => void
}) {
  const parsed = useMemo(() => parseAnswer(text, citations), [text, citations])
  const [showEvidence, setShowEvidence] = useState(parsed.body.length === 0)

  const sources = citations.map(
    (citation, index) =>
      `${index + 1}. ${titles.get(citation.document_id) ?? 'Документ'}, ${pageLabel(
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
    <article className="max-w-3xl">
      <div className="flex items-baseline gap-2 text-xs text-neutral-500">
        <span className="font-medium text-neutral-700">Ответ</span>
        {ts ? <span>{formatTime(ts)}</span> : null}
      </div>

      <div className="mt-2 rounded-2xl border border-neutral-200 bg-white p-4 shadow-sm">
        {parsed.body.length > 0 ? <AnswerText pieces={parsed.body} onCite={open} /> : null}

        {parsed.truncated ? (
          <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
            Фрагмент документа был обрезан, поэтому ответ может быть неполным. Откройте источник,
            чтобы прочитать текст целиком.
          </p>
        ) : null}

        {parsed.evidence.length > 0 ? (
          <div className="mt-3 border-t border-neutral-100 pt-3">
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
                  <li
                    key={index}
                    className="border-l-2 border-neutral-200 pl-3 text-sm text-neutral-700"
                  >
                    <AnswerText pieces={item.pieces} onCite={open} />
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        {citations.length > 0 ? (
          <div className="mt-3 border-t border-neutral-100 pt-3">
            <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-500">
              Источники
            </h3>
            <ol className="mt-1 space-y-0.5">
              {citations.map((citation, index) => (
                <li key={`${citation.chunk_id}-${index}`}>
                  <button
                    type="button"
                    onClick={() => onSelect(citation)}
                    className="flex min-h-11 w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-neutral-50 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-neutral-900"
                  >
                    <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-neutral-900 text-[11px] font-semibold text-white">
                      {index + 1}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm text-neutral-900">
                        {titles.get(citation.document_id) ?? 'Документ'}
                      </span>
                      <span className="block text-xs text-neutral-500">
                        {pageLabel(citation.page_from, citation.page_to)}
                      </span>
                    </span>
                    <span aria-hidden="true" className="text-neutral-400">
                      ›
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </div>
        ) : null}

        <div className="mt-2 flex flex-wrap items-center justify-end border-t border-neutral-100 pt-2">
          <CopyButton text={copyText} />
        </div>
      </div>
    </article>
  )
}
