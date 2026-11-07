import { useId, useState } from 'react'

import type { AnswerPiece } from '@/lib/answer'

import { AnswerText } from './AnswerText'
import { Button } from './ui'

/**
 * The refusal the deeper answerer was given, folded into one row.
 *
 * It is compressed, not deleted: a second answer only reads as an answer to the same
 * question when the reader can see that the first pass had already said no, and why. The
 * row is the button, so the folded sentence costs nothing until it is asked for.
 */
export function FirstRefusal({ text }: { text: string }) {
  const id = useId()
  const [open, setOpen] = useState(false)
  return (
    <div className="mb-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        className="inline-flex min-h-11 items-center gap-1.5 text-caption text-ink-soft transition-colors duration-150 ease-out-quick can-hover:text-ink md:min-h-0"
      >
        Первый проход ответил отказом
        <svg
          viewBox="0 0 10 6"
          aria-hidden="true"
          className={`size-2.5 transition-transform duration-150 ease-out-quick ${open ? 'rotate-180' : ''}`}
        >
          <path d="M1 1l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.2" />
        </svg>
      </button>
      <p
        id={id}
        hidden={!open}
        className="mt-1 border-l-2 border-rule pl-3 text-small leading-5 text-ink-soft"
      >
        {text}
      </p>
    </div>
  )
}

/**
 * A refusal, and the one thing a refusal makes possible.
 *
 * One box, one verdict: the state, then the answerer's own words, then the action. A
 * refusal is not an answer with a note on it, so its prose does not get the answer's size
 * or the answer's place, and the action answers *this* question — which is why the door
 * sits inside the box and not under the page.
 *
 * The door is drawn only when the deployment holds a second answerer (`canEscalate`): a
 * button that re-asks a one-answerer pipeline promises a second pass that cannot happen and
 * spends the reader's minute to return the refusal they just read.
 */
export function Refusal({
  pieces,
  deeperFailed = false,
  canEscalate = false,
  onEscalate,
  onRetry,
  onCite,
}: {
  pieces: AnswerPiece[]
  /** The deep pass started and never finished: the text is the first refusal again. */
  deeperFailed?: boolean
  canEscalate?: boolean
  onEscalate?: () => void
  /** The same question again, after a deep pass that did not finish or also refused. */
  onRetry?: () => void
  onCite: (number: number) => void
}) {
  return (
    <div className="mb-3 border border-rule bg-paper px-3 py-2">
      {deeperFailed ? (
        <p className="text-small text-ink">Второй проход не дошёл до конца.</p>
      ) : null}
      {pieces.length > 0 ? (
        <AnswerText
          className={`text-small leading-5 ${deeperFailed ? 'mt-1 text-ink-soft' : 'text-ink'}`}
          pieces={pieces}
          onCite={onCite}
        />
      ) : (
        <p className="text-small leading-5 text-ink">По этим документам ответа на вопрос нет.</p>
      )}
      {canEscalate && onEscalate ? (
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
          <Button size="sm" onClick={onEscalate}>
            Спросить глубже
          </Button>
          {/* The price, not a second name for the action: one sentence, no number the
              server has not confirmed. */}
          <span className="text-caption text-ink-faint">Второй проход — только после отказа.</span>
        </div>
      ) : null}
      {onRetry ? (
        <div className="mt-2">
          <Button size="sm" variant="secondary" onClick={onRetry}>
            Повторить
          </Button>
        </div>
      ) : null}
    </div>
  )
}
