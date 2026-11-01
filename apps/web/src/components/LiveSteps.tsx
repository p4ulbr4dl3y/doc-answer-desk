import { Spinner } from './ui'

/**
 * While a turn runs, one calm line: the documents are being read. The retrieval steps,
 * their durations and the number of passages each one looked at belong to the pipeline's
 * own log, not to the person waiting for an answer - so a finished turn shows nothing
 * here at all. The citations under the answer are the evidence that matters.
 */
export function LiveSteps({ pending = false }: { pending?: boolean }) {
  if (!pending) return null

  // `Spinner` is already a live region; a second `role="status"` around it made a screen
  // reader announce the same wait twice.
  return (
    <div className="max-w-3xl px-1 py-2">
      <Spinner label="Ищу в документах…" />
    </div>
  )
}
