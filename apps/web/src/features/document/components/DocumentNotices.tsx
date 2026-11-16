import type { CorrectionPage } from '@/api/types'
import type { ViewMode } from '@/components/DocumentView'
import { ViewSwitch } from '@/components/DocumentView'
import { ReviewPanel } from '@/components/ReviewPanel'
import { Button, ErrorNotice } from '@/components/ui'

import { ScanLampToggle } from './parts'

/** The three answers the server owes about the document itself, above its text. */
export function DocumentErrors({
  renameError,
  deleteError,
  rereadError,
  downloadError,
}: {
  renameError: unknown
  deleteError: unknown
  rereadError: unknown
  downloadError?: unknown
}) {
  return (
    <>
      {renameError ? <ErrorNotice error={renameError} title="Название не сохранилось" /> : null}
      {deleteError ? <ErrorNotice error={deleteError} title="Документ не удалился" /> : null}
      {rereadError ? (
        <ErrorNotice error={rereadError} title="Документ не поставлен в очередь" />
      ) : null}
      {downloadError ? <ErrorNotice error={downloadError} title="Оригинал не скачался" /> : null}
    </>
  )
}

/**
 * The one switch that changes how a scan is drawn.
 *
 * A format that can hold a scan is not a document that has one, so nothing is offered
 * until the probe answers: a corpus without scans would otherwise pay one 410 per page.
 * When the probe fails for a reason other than «no raster», the screen says so — the scan
 * may exist and the server simply could not render it, and silence would read as absence.
 */
export function ScanBar({
  scanAvailable,
  scanPending = false,
  rasterBroken,
  mode,
  onModeChange,
  onRetry,
}: {
  comparing?: boolean
  scanAvailable: boolean
  scanPending?: boolean
  rasterBroken: boolean
  mode: ViewMode
  onModeChange: (mode: ViewMode) => void
  onRetry: () => void
}) {
  return (
    <>
      {scanAvailable ? (
        <div className="mx-auto flex w-full max-w-sheet items-start justify-between gap-2">
          <ViewSwitch mode={mode} onChange={onModeChange} />
          {mode === 'text' ? null : <ScanLampToggle />}
        </div>
      ) : scanPending ? (
        <div
          aria-hidden="true"
          data-scan-bar-placeholder="true"
          className="mx-auto flex w-full max-w-sheet items-start justify-between gap-2"
        >
          <div className="mb-2 inline-flex rounded-control border border-transparent p-0.5">
            <span className="min-h-11 w-56 rounded-control bg-rule/40 md:min-h-7" />
          </div>
        </div>
      ) : null}

      {rasterBroken ? (
        <div className="mx-auto flex w-full max-w-sheet items-center justify-between gap-3">
          <p className="text-caption text-ink-soft">
            Скан не открылся: страницу не удалось отрисовать. Текст читается как обычно.
          </p>
          <Button variant="ghost" size="sm" onClick={onRetry}>
            Повторить
          </Button>
        </div>
      ) : null}
    </>
  )
}

/**
 * What the server says about the reading as a whole, above the pages it describes.
 *
 * Only the whole document: a window of it would print a count that is about the file above
 * a text that is only part of it.
 */
export function ReviewCard({
  pages,
  corrected,
  onGoToPage,
  next,
  onReview,
  reindexing,
}: {
  pages: CorrectionPage[]
  corrected: number
  onGoToPage: (index: number) => void
  next?: number | null
  onReview?: (index: number) => void
  reindexing?: boolean
}) {
  return (
    <div className="mx-auto w-full max-w-sheet">
      <ReviewPanel
        pages={pages}
        corrected={corrected}
        onGoToPage={onGoToPage}
        next={next}
        onReview={onReview}
        reindexing={reindexing}
      />
    </div>
  )
}
