import { useMemo, useState } from 'react'

import type { Citation, EscalationInfo } from '@/api/types'
import { answerAsText, parseAnswer } from '@/lib/answer'
import { citationKey, citationUrl } from '@/lib/citation'
import { deepSearchLabel } from '@/lib/escalation'
import { citedPageLabel, formatTime } from '@/lib/format'
import { OPTION_HOVER } from '@/lib/listbox'

import { AnswerText } from './AnswerText'
import { CopyButton } from './CopyButton'
import { Button } from './ui'
import { FirstRefusal, Refusal } from './Refusal'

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

// The marker stroke of the open source sits on the row's own edge, so the number, the name
// and the "open now" state share one line and one hit area. The stroke is the state, not a
// second box: without it the reader has to compare the number against the panel. The
// pointer adds no surface either — a hovered row used to take exactly the open row's fill,
// which made two sources read as open at once.
const SOURCE_ROW =
  `flex min-h-11 w-full items-center gap-3 rounded-control border-l-2 px-1 py-1.5 text-left transition-colors duration-150 ease-out-quick ${OPTION_HOVER}` // design-allow: R9 ADR-0064

function documentLabel(documents: Map<string, DocumentRef>, documentId: string): string {
  const ref = documents.get(documentId)
  return ref?.title ?? (ref?.missing ? GONE : 'Документ')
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
        className={`${SOURCE_ROW} ${active ? ACTIVE_ROW : 'border-transparent'}`}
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
  escalation,
  canEscalate = false,
  onEscalate,
  onRetry,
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
  /** Set when a deeper answerer ran after this refusal: who it was, how it ended, what it cost. */
  escalation?: EscalationInfo | null
  /** The pipeline holds a second answerer, so the door to it is a promise it can keep. */
  canEscalate?: boolean
  /** Run the deeper pass on this question, from the refusal itself. */
  onEscalate?: () => void
  /** Ask the same question again: the exit from a deep pass that did not finish. */
  onRetry?: () => void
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
  // A hand-off happened, whether it produced an answer or not: the reader is owed the
  // name of the pass that answered them and what it cost.
  const deep = escalation ?? null
  const deeperFailed = deep?.outcome === 'failed'
  const firstRefusal = deep?.first_refusal.trim() ?? ''

  function open(number: number) {
    const citation = citations[number - 1]
    if (citation) onSelect(citation)
  }

  return (
    // An answer is the page, not a card in a grid of cards: it sits on the paper with
    // only its own heading rule above it.
    <article>
      <div className="flex items-center gap-2">
        {/* The heading carries the state, so a refusal is never read as an answer that
            happens to be short. */}
        <h2 className="rule-label">{refused ? 'Ответа нет' : 'Ответ'}</h2>
        {deep ? (
          <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
            {deepSearchLabel(deep.seconds)}
          </span>
        ) : null}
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
        {firstRefusal && firstRefusal !== text.trim() ? <FirstRefusal text={firstRefusal} /> : null}

        {refused ? (
          <Refusal
            pieces={parsed.body}
            deeperFailed={deeperFailed}
            // The door appears where no deeper pass has run yet; once one has, the only
            // action left is the same question again, and the two never share a box.
            canEscalate={deep === null && canEscalate}
            onEscalate={deep === null ? onEscalate : undefined}
            onRetry={deep !== null ? onRetry : undefined}
            onCite={open}
          />
        ) : null}

        {!refused && parsed.body.length > 0 ? (
          <AnswerText pieces={parsed.body} onCite={open} />
        ) : null}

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
