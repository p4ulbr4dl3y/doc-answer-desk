import { ApiError, describeError } from '@/lib/errors'
import { plural } from '@/lib/format'
import type { RegionBox } from '@/lib/region'

import { Button, Spinner } from './ui'

/**
 * The reason a read failed, in words that name the next move.
 *
 * A 400 means the rectangle itself was wrong (a smudge, or a drag that ended off the page)
 * and the answer is to draw it again; anything else is the engine or the connection, which
 * the person cannot fix by redrawing.
 */
function regionError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 400)
      return 'Область слишком мелкая или целиком вне страницы. Выделите её заново.'
    if (error.code === 'PermanentError')
      return 'Движок не смог прочитать эту область. Попробуйте выделить её уже.'
  }
  return describeError(error)
}

/**
 * What came back from a region a person drew on the scan (ADR-0044).
 *
 * The text is shown before it is accepted: a figure's labels are read at a fraction of the
 * page's legibility, and the only way to know whether the engine guessed is to look. Nothing
 * is written here — «Вставить в правку» hands the lines to the editor, and the editor's own
 * save is what commits them.
 */
export function RegionRead({
  busy,
  error,
  texts,
  onInsert,
  onDismiss,
}: {
  box: RegionBox
  busy: boolean
  error: unknown
  /** The lines the engine returned, in reading order; empty when it found nothing to say. */
  texts: readonly string[]
  onInsert: () => void
  onDismiss: () => void
}) {
  const silent = !busy && !error && texts.length === 0
  // The rectangle's size in page units is not a fact the reader decided anything from:
  // what came back is the only thing this panel is here to say.
  const headline = busy
    ? 'Читаю область…'
    : error
      ? 'Область не прочитана'
      : texts.length > 0
        ? `Прочитано: ${texts.length} ${plural(texts.length, 'блок', 'блока', 'блоков')}`
        : 'Область прочитана'

  return (
    <div className="space-y-2 border border-rule bg-paper px-3 py-2" data-region-read="true">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-caption text-ink-soft">{headline}</p>
        <Button variant="ghost" size="sm" onClick={onDismiss} disabled={busy}>
          Убрать
        </Button>
      </div>

      {busy ? <Spinner label="Читаю область…" /> : null}

      {error ? (
        <p className="text-small text-ink-soft" data-region-error="true">
          {regionError(error)}
        </p>
      ) : null}

      {texts.length > 0 ? (
        <ol className="space-y-1 border-l border-rule pl-2 text-small text-ink-soft">
          {texts.map((text, position) => (
            <li key={`${position}:${text.slice(0, 16)}`} className="line-clamp-2" title={text}>
              {text}
            </li>
          ))}
        </ol>
      ) : null}

      {silent ? (
        <p className="text-small text-ink-soft" data-region-silent="true">
          Движок не увидел здесь текста. Это бывает с рисунками и схемами: подписи в них для
          распознавания — часть картинки, а не строки.
        </p>
      ) : null}

      {texts.length > 0 && !busy ? (
        <Button variant="secondary" size="sm" onClick={onInsert}>
          Вставить в правку
        </Button>
      ) : null}
    </div>
  )
}
