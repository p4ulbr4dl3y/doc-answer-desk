import { ErrorNotice, Spinner } from '@/components/ui'

/** Loading and retry affordances for the independent dialogue and corpus requests. */
export function SessionNotices({
  showSession,
  pending,
  hasSessionError,
  sessionError,
  onRetrySession,
  hasCorpusError,
  corpusError,
  onRetryCorpus,
}: {
  showSession: boolean
  pending: boolean
  hasSessionError: boolean
  sessionError: unknown
  onRetrySession: () => void
  hasCorpusError: boolean
  corpusError: unknown
  onRetryCorpus: () => void
}) {
  return (
    <>
      {showSession && pending ? <Spinner label="Загружаю диалог…" /> : null}
      {showSession && hasSessionError ? (
        <ErrorNotice error={sessionError} title="Диалог не загрузился" onRetry={onRetrySession} />
      ) : null}
      {hasCorpusError ? (
        <ErrorNotice error={corpusError} title="Документы не загрузились" onRetry={onRetryCorpus} />
      ) : null}
    </>
  )
}
