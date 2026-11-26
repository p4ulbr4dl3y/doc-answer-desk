import { useMemo } from 'react'

import type { Citation, EscalationInfo } from '@/api/types'
import type { AnswerBodyPart } from '@/lib/answer'
import { answerAsText, layoutAnswer, plainAnswer } from '@/lib/answer'
import { citationKey, citationUrl } from '@/lib/citation'
import { deepSearchLabel } from '@/lib/escalation'
import { formatTime } from '@/lib/format'
import { rowNumbers, sourceGroups, sourceName, sourcePage } from '@/lib/sourceView'

import { AnswerText } from './AnswerText'
import { CopyButton } from './CopyButton'
import { ClarifyOptionsBar, EscalationBlock } from './QualityChatExtras'
import { Refusal } from './Refusal'

/** What a citation can say about its document without fetching the document itself. */
export type DocumentRef = {
  title: string | null
  /** The index says this document is gone: named as gone, not openable. */
  missing: boolean
  /**
   * A fragment of a live turn, shown before the answer named its sources. It is not a
   * document that disappeared — nothing has been asked about this id yet — and saying so
   * would be the screen inventing a verdict for a document it has not looked up.
   */
  unnamed?: boolean
  /** Page count, when the screen knows it; `1` means a page number adds nothing. */
  pages?: number
}

/** The one way this app says "this is the one you are looking at". */
const ACTIVE_ROW = 'bg-marker-soft/60 font-medium'

const SOURCE_ROW =
  'flex min-h-11 w-full items-center gap-3 rounded-control px-2 py-1.5 text-left transition-colors duration-150 ease-out-quick can-hover:bg-marker-soft/60 can-hover:text-ink'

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
  label,
  page,
  pass,
  missing,
  active,
  onSelect,
}: {
  citation: Citation
  label: string
  page: string
  /** The number on the square: one, or the range when several citations share the row. */
  pass: string
  missing: boolean
  active: boolean
  onSelect: (citation: Citation) => void
}) {
  const body = (
    <>
      <span
        aria-hidden="true"
        className={`flex min-h-6 min-w-6 max-w-28 shrink-0 flex-wrap items-center justify-center rounded-control border px-1.5 py-0.5 text-center font-mono text-caption leading-4 whitespace-normal wrap-anywhere ${
          missing ? 'border-rule text-ink-faint' : 'border-ink bg-ink text-sheet'
        }`}
      >
        {pass}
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
        className={`${SOURCE_ROW} ${active ? ACTIVE_ROW : ''}`}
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
  body = [],
  citations,
  ts,
  documents,
  onSelect,
  activeKeys,
  refused,
  fragmentsCut = false,
  escalation,
  canEscalate = false,
  onEscalate,
  onRetry,
  decision = '',
  clarifyOptions = [],
  onSelectOption,
  ticketId = '',
  ticketNumber = '',
  ticketEmailTo = '',
  ticketEmailSubject = '',
}: {
  /** Streaming plain prose before the server-laid-out `body` arrives. */
  text: string
  /** The answer laid out for a reader (ADR-0078): prose around resolved source numbers. */
  body?: AnswerBodyPart[]
  citations: Citation[]
  ts?: string | null
  documents: Map<string, DocumentRef>
  onSelect: (citation: Citation) => void
  /** The sources the panel is showing, so the list can say which row it is. */
  activeKeys?: ReadonlySet<string>
  /** The answerer says the documents do not answer the question. */
  refused?: boolean
  /** The server marked that fragments behind this answer were trimmed. */
  fragmentsCut?: boolean
  /** Set when a deeper answerer ran after this refusal: who it was, how it ended, what it cost. */
  escalation?: EscalationInfo | null
  /** The pipeline holds a second answerer, so the door to it is a promise it can keep. */
  canEscalate?: boolean
  /** Run the deeper pass on this question, from the refusal itself. */
  onEscalate?: () => void
  /** Ask the same question again: the exit from a deep pass that did not finish. */
  onRetry?: () => void
  decision?: '' | 'answer' | 'clarify' | 'escalate'
  clarifyOptions?: readonly string[]
  onSelectOption?: (option: string) => void
  ticketId?: string
  ticketNumber?: string
  ticketEmailTo?: string
  ticketEmailSubject?: string
}) {
  const safeCitations = useMemo(() => citations ?? [], [citations])
  const parsed = useMemo(
    () => (body.length > 0 ? layoutAnswer(body, safeCitations) : plainAnswer(text)),
    [body, text, safeCitations],
  )
  const cut = fragmentsCut

  /** "" for a one-page document: the page number is the whole document there. */
  const pageOf = (citation: Citation) => sourcePage(citation, documents)
  // Two chunks of one page are one source: the list prints one row, and a copied answer
  // prints one line, not the same address twice.
  const groups = useMemo(() => sourceGroups(safeCitations), [safeCitations])
  const sources = groups.map((group) => {
    const { citation } = group
    const page = pageOf(citation)
    const name = sourceName(documents, citation.document_id)
    const label = page ? `${name}, ${page}` : name
    // A copied answer has to stay checkable: every source carries the address of the
    // pages and of the blocks it was taken from, so the reader opens the fragment itself.
    return documents.get(citation.document_id)?.missing
      ? label
      : `${label} — ${citationUrl(citation)}`
  })
  const copyText = answerAsText(parsed, sources)
  // A hand-off happened, whether it produced an answer or not: the reader is owed the
  // name of the pass that answered them and what it cost.
  const deep = escalation ?? null
  const deeperFailed = deep?.outcome === 'failed'

  function open(number: number) {
    const citation = safeCitations[number - 1]
    if (citation) onSelect(citation)
  }

  return (
    // An answer is the page, not a card in a grid of cards: it sits on the paper with
    // only its own heading rule above it.
    <article>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        {/* The heading carries the state, so a refusal is never read as an answer that
            happens to be short. */}
        {/* One heading, and it names the state rather than the object: a refusal, a
            clarifying question and an escalation are three different answers, and a
            reader who sees «ОТВЕТ» over all three learns to read the label as decoration. */}
        <h2 className="rule-label shrink-0">
          {ticketNumber
            ? 'Передано в Службу качества'
            : decision === 'clarify'
              ? 'Нужно уточнение'
              : refused
                ? 'Ответа нет'
                : 'Ответ'}
        </h2>
        {deep ? (
          <span className="numeric font-mono text-caption text-ink-faint">
            {deepSearchLabel(deep.seconds)}
          </span>
        ) : null}
        {ts ? (
          <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
            {formatTime(ts)}
          </span>
        ) : null}
        {/* The action sits with the answer it copies, not under its sources; clarifying
            questions and escalated Quality Service tickets are prompts, not answers. */}
        {decision !== 'clarify' && !ticketNumber ? (
          <CopyButton
            text={copyText}
            idle="Скопировать ответ"
            done="Ответ скопирован"
            failed="Не удалось скопировать"
          />
        ) : null}
      </div>

      <div className="mt-2 border-t border-rule pt-3">
        {refused ? (
          <Refusal
            pieces={parsed.body}
            deeperFailed={deeperFailed}
            // The door appears where no deeper pass has run yet and no Quality Service
            // ticket was already opened; once one has, the only action left is the same
            // question again, and the two never share a box.
            canEscalate={deep === null && canEscalate && !ticketNumber}
            onEscalate={deep === null && !ticketNumber ? onEscalate : undefined}
            onRetry={deep !== null ? onRetry : undefined}
            onCite={open}
          />
        ) : null}

        {!refused && parsed.body.length > 0 ? (
          <AnswerText pieces={parsed.body} onCite={open} />
        ) : null}

        {clarifyOptions.length > 0 ? (
          <ClarifyOptionsBar options={clarifyOptions} onSelectOption={onSelectOption} />
        ) : null}

        {ticketNumber ? (
          <EscalationBlock
            ticketId={ticketId}
            ticketNumber={ticketNumber}
            ticketEmailTo={ticketEmailTo}
            ticketEmailSubject={ticketEmailSubject}
          />
        ) : null}

        {cut ? (
          <p className="mt-3 border border-azure/20 bg-azure-soft px-3 py-2 text-small leading-5 text-ink">
            Текст документа был обрезан, поэтому ответ может быть неполным. Откройте источник, чтобы
            прочитать страницу целиком.
          </p>
        ) : null}

        {safeCitations.length > 0 ? (
          <div className="mt-4 border-t border-rule pt-3">
            <h3 className="rule-label">Источники</h3>
            <ol className="mt-1 divide-y divide-rule/70">
              {groups.map((group) => {
                const { citation, numbers } = group
                // A source the answer named twice is still one place: the row is active
                // while any citation that landed on it is open in the panel.
                const active = safeCitations.some(
                  (item, index) =>
                    numbers.includes(index + 1) &&
                    (activeKeys?.has(citationKey(item)) ||
                      activeKeys?.has(`${item.document_id}:${item.page_from}:${item.page_to}`) ||
                      false),
                )
                return (
                  <CitationRow
                    key={group.key}
                    citation={citation}
                    label={sourceName(documents, citation.document_id)}
                    page={pageOf(citation)}
                    pass={rowNumbers(numbers)}
                    missing={documents.get(citation.document_id)?.missing === true}
                    active={active}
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
