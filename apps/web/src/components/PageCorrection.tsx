import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import { doubted, type DraftBlock } from '@/lib/corrections'

import { PageDoubt } from './PageDoubt'
import { PageEditor, type CorrectionResult } from './PageEditor'
import { Button } from './ui'

/**
 * The way into the editor of one page.
 *
 * Two voices for one act. A page the report doubts wears the button: it is a task, and the
 * row it stands in already says why. A page the report calls clean keeps the same button out
 * of the way — hidden while the pointer is elsewhere, printed the moment it arrives or the
 * keyboard reaches it, and simply printed on a screen with no pointer to arrive with. The
 * trade is deliberate: 126 visible buttons would be noise, and no button at all is a reader
 * who found a typo with no way to say so.
 *
 * The name is the words on the button — «Правка» — and the page it belongs to is in the
 * accessible name, because the page's number is what tells two of them apart.
 */
export function PageEditAction({
  index,
  onClick,
  quiet = false,
}: {
  index: number
  onClick: () => void
  quiet?: boolean
}) {
  if (quiet) {
    // The quiet voice wears the page's own type, not a button's box: the row it stands in is
    // a line of chrome («СТР. 12»), and a 32px control in it made the line 41 px tall —
    // fifteen pixels of air added to every page in the document by a word nobody pressed.
    // It keeps the 44px target on a touch screen, where the line has no pointer to hide from.
    return (
      <button
        type="button"
        onClick={onClick}
        aria-label={`Правка страницы ${index + 1}`}
        className="rule-label -my-1 min-h-11 shrink-0 rounded-control px-1 transition-[background-color,color,opacity] duration-150 ease-out-quick enabled:can-hover:bg-rule/60 enabled:can-hover:text-ink focus-visible:bg-rule/60 focus-visible:text-ink md:min-h-6 hoverable:opacity-0 hoverable:group-hover/page:opacity-100 hoverable:group-focus-within/page:opacity-100"
      >
        Правка
      </button>
    )
  }
  return (
    <Button
      variant="secondary"
      size="sm"
      onClick={onClick}
      aria-label={`Правка страницы ${index + 1}`}
    >
      Правка
    </Button>
  )
}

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
  targetBlockId,
  saving,
  restoring,
  onEdit,
  onSave,
  onCancel,
  onReload,
  onRestore,
  onReread,
  onDirtyChange,
  onRegisterSave,
  hideBottomActions,
  rereading = false,
  rereadLabel,
  canEditWithoutRow = false,
  line = false,
  seed,
  children,
}: {
  page: Page
  /** The server's report row: the revision a write must echo, and the reasons to show. */
  row: CorrectionPage | undefined
  /** `ingest` on this token — without it there is nothing to offer. */
  allowed: boolean
  editing: boolean
  targetBlockId?: string | null
  saving: boolean
  restoring: boolean
  onEdit: () => void
  onSave: (body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  onReload: () => void
  onRestore: (() => Promise<void>) | undefined
  /** Read this page again with the OCR engine; the editor closes on the new reading. */
  onReread?: () => Promise<void>
  onDirtyChange?: (dirty: boolean) => void
  onRegisterSave?: (fn: (() => Promise<void>) | null) => void
  hideBottomActions?: boolean
  rereading?: boolean
  rereadLabel?: string
  /** The report cannot mention a page with no text at all, but it can still be typed. */
  canEditWithoutRow?: boolean
  /** This screen prints the page's own line («СТР. 12»), which can carry the way in. */
  line?: boolean
  /** Lines read from a region of the scan; they arrive with the editor, not before it. */
  seed?: readonly DraftBlock[]
  /** How this page is read when it is not being edited. */
  children: React.ReactNode
}) {
  const revision = row?.revision ?? 0
  // The permission is the gate; the report only decides how loud the door is. The report
  // names the pages whose reading is doubtful, and on a corpus where it names none — every
  // page of every document here — the report was the only way in, so a person who saw a
  // wrong word had no door at all. A page with a doubt wears the button; a clean page keeps
  // it quiet until the reader aims at the page (see `PageEditAction`).
  const flagged = doubted(row, canEditWithoutRow)
  const offer = allowed && !editing && !line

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
        targetBlockId={targetBlockId}
        restoring={restoring}
        onSave={onSave}
        onCancel={onCancel}
        onReload={onReload}
        onRestore={onRestore}
        onReread={onReread}
        rereading={rereading}
        rereadLabel={rereadLabel}
        seed={seed}
        onDirtyChange={onDirtyChange}
        onRegisterSave={onRegisterSave}
        hideBottomActions={hideBottomActions}
      />
    )
  }

  return (
    <>
      {line ? null : (
        <div
          className={`flex flex-wrap items-baseline justify-between gap-2 ${offer || flagged ? 'mb-3' : ''}`}
        >
          <PageDoubt reasons={row?.reasons ?? []} revision={revision} />
          {offer ? <PageEditAction index={page.index} onClick={onEdit} quiet={!flagged} /> : null}
        </div>
      )}
      {children}
    </>
  )
}
