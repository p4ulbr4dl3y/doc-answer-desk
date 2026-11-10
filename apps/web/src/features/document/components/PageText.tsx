import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import { DocumentView } from '@/components/DocumentView'
import type { ViewMode } from '@/components/DocumentView'
import { PageCorrection } from '@/components/PageCorrection'
import type { CorrectionResult } from '@/components/PageEditor'
import type { DraftBlock } from '@/lib/corrections'
import type { Block } from '@/lib/document'

import { EmptyPageText } from './parts'

/**
 * One page of text, in either of the two places it is read.
 *
 * The single column and the text half of «Скан и текст» both let a person correct the page,
 * and both print the same bookkeeping: the route owns the machinery, this owns one page's
 * arrangement of it. A page emptied by the copy of the title the OCR left as a heading is
 * still a page, so it says it has no text rather than rendering as a bare sheet.
 */
export function PageText({
  page,
  blocks,
  row,
  allowed,
  editing,
  targetBlockId,
  saving,
  restoring,
  rereading,
  seed,
  query,
  mode,
  scanAvailable,
  documentId,
  line,
  onModeChange,
  onEdit,
  onEditBlock,
  onSave,
  onCancel,
  onReload,
  onRestore,
  onReread,
}: {
  page: Page
  blocks: Block[]
  row: CorrectionPage | undefined
  allowed: boolean
  editing: boolean
  targetBlockId?: string | null
  saving: boolean
  restoring: boolean
  rereading: boolean
  seed: readonly DraftBlock[] | undefined
  query: string
  mode: ViewMode
  scanAvailable: boolean
  documentId: string
  line: boolean
  onModeChange: (mode: ViewMode) => void
  onEdit: () => void
  onEditBlock?: (blockId: string) => void
  onSave: (body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  onReload: () => void
  onRestore: (() => Promise<void>) | undefined
  onReread: () => Promise<void>
}) {
  return (
    <PageCorrection
      page={page}
      row={row}
      allowed={allowed}
      editing={editing}
      targetBlockId={targetBlockId}
      canEditWithoutRow={blocks.length === 0}
      line={line}
      saving={saving}
      restoring={restoring}
      onEdit={onEdit}
      onSave={onSave}
      onCancel={onCancel}
      onReload={onReload}
      onRestore={onRestore}
      onReread={onReread}
      rereading={rereading}
      seed={seed}
    >
      {blocks.length > 0 ? (
        <DocumentView
          blocks={blocks}
          query={query}
          mode={mode}
          onModeChange={onModeChange}
          onEditBlock={allowed ? onEditBlock : undefined}
          scan={
            scanAvailable
              ? {
                  documentId,
                  page,
                  blockIds: [],
                  defaultMode: 'text',
                  expandable: true,
                  flat: true,
                }
              : undefined
          }
        />
      ) : (
        <EmptyPageText scan={scanAvailable} />
      )}
    </PageCorrection>
  )
}
