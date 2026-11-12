import { describeError } from '@/lib/errors'

import { ErrorReport } from './ErrorReport'
import { IconButton } from './ui'

/** The error keeps its words; only the retry already named by this alert becomes a sign. */
export function ErrorNotice({
  error,
  title = 'Не удалось загрузить',
  onRetry,
}: {
  error: unknown
  title?: string
  onRetry?: () => void
}) {
  return (
    <div
      role="alert"
      className="rounded-control border border-rust/30 bg-rust-soft px-4 py-3 text-small"
    >
      <p className="font-medium text-rust">{title}</p>
      <p className="mt-1 break-words text-ink-soft">
        {typeof error === 'string' ? error : describeError(error)}
      </p>
      <ErrorReport error={error} />
      {onRetry ? (
        <div className="mt-3">
          <IconButton
            variant="secondary"
            icon="retry"
            label="Повторить"
            title={`Повторить: ${title}`}
            onClick={onRetry}
          />
        </div>
      ) : null}
    </div>
  )
}
