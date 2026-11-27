import { describeCode } from '@/lib/errors'

import { Button } from './ui'

/**
 * The code the journal records for a turn the reader stopped (`services/sessions.py`).
 * A stop is not a failure: nothing went wrong, the answer was simply not wanted.
 */
const STOPPED = 'Cancelled'

/**
 * A question that ended without an answer: stopped by the reader, failed by the pipeline,
 * or left open by a build that could not close its turn.
 *
 * The question is printed above it, so the block never repeats it. It says what happened
 * and offers the one thing a reader wants next. A failed turn can be asked again; a stopped
 * one cannot - its question is already in the append-only journal, and a retry would print
 * the same question twice - so a stop only says so, and the field below is the way on.
 *
 * The surface and wording mirror `ErrorNotice` on purpose: one shape means "this part did
 * not work", whether the failure is a request the screen made or a turn the journal closed.
 * The report button is left out: a journey through a finished turn has no live request to
 * attach a diagnostic to.
 */
export function TurnNotice({ code, onRetry }: { code?: string; onRetry?: () => void }) {
  const stopped = code === STOPPED
  const sentence =
    describeCode(code) ??
    (code
      ? 'Ответ не получен: ход прервался. Попробуйте ещё раз.'
      : 'Этот вопрос остался без ответа. Задайте его снова — откроется новый ход.')
  return (
    <div role="status" className="rounded-control border border-rule bg-sheet px-4 py-3 text-small">
      <p className="font-medium text-ink">{stopped ? 'Ответ остановлен' : 'Ответ не получен'}</p>
      <p className="mt-1 break-words text-ink-soft">{sentence}</p>
      {!stopped && onRetry ? (
        <div className="mt-3">
          <Button variant="secondary" size="sm" onClick={onRetry}>
            Повторить вопрос
          </Button>
        </div>
      ) : null}
    </div>
  )
}
