import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import type { DraftBlock } from '@/lib/corrections'

import { PageDoubt } from './PageDoubt'
import { PageEditor, type CorrectionResult } from './PageEditor'
import { Button } from './ui'

/**
 * The correction furniture of one page: the machine's doubt, the way in, and the editor.
 *
 * One page is read in two places — the text column and the text half of «Скан и текст» — and
 * both must let a person fix it, or the mode with the scan next to the text would be the one
 * mode where the reading cannot be corrected. The page's own view is passed as children: this
 * component owns the bookkeeping, not the text.
 */
export function PageCorrection({
  page,
  row,
  allowed,
  editing,
  saving,
  restoring,
  onEdit,
  onSave,
  onCancel,
  onReload,
  onRestore,
  onReread,
  rereading = false,
  canEditWithoutRow = false,
  seed,
  children,
}: {
  page: Page
  /** The server's report row: the revision a write must echo, and the reasons to show. */
  row: CorrectionPage | undefined
  /** `ingest` on this token — without it there is nothing to offer. */
  allowed: boolean
  editing: boolean
  saving: boolean
  restoring: boolean
  onEdit: () => void
  onSave: (body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  onReload: () => void
  onRestore: (() => Promise<void>) | undefined
  /** Read this page again with the OCR engine; the editor closes on the new reading. */
  onReread?: () => Promise<void>
  rereading?: boolean
  /** The report cannot mention a page with no text at all, but it can still be typed. */
  canEditWithoutRow?: boolean
  /** Lines read from a region of the scan; they arrive with the editor, not before it. */
  seed?: readonly DraftBlock[]
  /** How this page is read when it is not being edited. */
  children: React.ReactNode
}) {
  const revision = row?.revision ?? 0
  const offer = allowed && !editing && (row !== undefined || canEditWithoutRow)

  if (editing) {
    return (
      <PageEditor
        /* Keyed by the revision the server reports: when a refetch brings a new one, the
           editor remounts on the fresh page instead of holding a draft that can only ever
           be refused again. */
        key={`${page.index}:${revision}:${seed?.[0]?.id ?? ''}`}
        page={page}
        doubt={row}
        saving={saving}
        restoring={restoring}
        onSave={onSave}
        onCancel={onCancel}
        onReload={onReload}
        onRestore={onRestore}
        onReread={onReread}
        rereading={rereading}
        seed={seed}
      />
    )
  }

  return (
    <>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <PageDoubt reasons={row?.reasons ?? []} revision={revision} />
        {offer ? (
          <Button
            variant="secondary"
            size="sm"
            onClick={onEdit}
            aria-label={`Правка страницы ${page.index + 1}`}
          >
            Правка
          </Button>
        ) : null}
      </div>
      {children}
    </>
  )
}
