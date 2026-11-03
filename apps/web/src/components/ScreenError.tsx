import { ErrorNotice } from '@/components/ui'

/**
 * What a screen shows when it could not be drawn at all — a query that threw where a
 * render expected data, a component that crashed on its own state.
 *
 * This is not a copy of the screen's own "not found" or "no access" verdicts: those are
 * answers about the document. This one says the screen is broken, prints the cause once,
 * and offers the one act that can change it. The shell above it keeps working, so the
 * reader is not trapped: the nav, the palette and the search field are all still there.
 */
export function ScreenError({ error, reset }: { error: unknown; reset: () => void }) {
  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-10">
      <ErrorNotice error={error} title="Экран не отрисовался" onRetry={reset} />
    </div>
  )
}
