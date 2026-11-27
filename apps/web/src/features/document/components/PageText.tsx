import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import { DocumentView } from '@/components/DocumentView'
import type { ViewMode } from '@/components/DocumentView'
import { PageCorrection } from '@/components/PageCorrection'
import type { CorrectionResult } from '@/components/PageEditor'
import {
  toDraft,
  toLayoutBody,
  setText,
  setType,
  removeBlock,
  insertRegionBlock,
  type DraftBlock,
} from '@/lib/corrections'
import type { Block } from '@/lib/document'
import type { RegionBox } from '@/lib/region'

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
  rereadLabel,
  seed,
  query,
  citedBlocks,
  mode,
  scanAvailable,
  documentId,
  line,
  onModeChange,
  onEdit,
  onSave,
  onCancel,
  onReload,
  onRestore,
  onReread,
  onDirtyChange,
  onRegisterSave,
  hideBottomActions,
  region,
  regionBusy,
  regionError,
  regionTexts,
  onSelectRegion,
  onDismissRegion,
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
  rereadLabel?: string
  seed: readonly DraftBlock[] | undefined
  query: string
  /** Blocks named by the citation that opened this page; empty means no highlight. */
  citedBlocks?: readonly string[]
  mode: ViewMode
  scanAvailable: boolean
  documentId: string
  line: boolean
  onModeChange: (mode: ViewMode) => void
  onEdit: () => void
  onSave: (body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  onReload: () => void
  onRestore: (() => Promise<void>) | undefined
  onReread: () => Promise<void>
  onDirtyChange?: (dirty: boolean) => void
  onRegisterSave?: (fn: (() => Promise<void>) | null) => void
  hideBottomActions?: boolean
  region?: RegionBox | null
  regionBusy?: boolean
  regionError?: unknown
  regionTexts?: readonly string[]
  onSelectRegion?: (box: RegionBox) => void
  onDismissRegion?: () => void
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
      rereadLabel={rereadLabel}
      seed={seed}
      onDirtyChange={onDirtyChange}
      onRegisterSave={onRegisterSave}
      hideBottomActions={hideBottomActions}
    >
      {blocks.length > 0 || (mode === 'scan' && scanAvailable) ? (
        <DocumentView
          blocks={blocks}
          query={query}
          activeBlockIds={citedBlocks}
          mode={mode}
          onModeChange={onModeChange}
          emptyText={<EmptyPageText scan={scanAvailable} />}
          scan={
            scanAvailable
              ? {
                  documentId,
                  page,
                  // The scan highlights the cited blocks as well: the reader came for the
                  // pixels of that passage, and a scan that draws them unmarked makes them
                  // find their own text in a picture.
                  blockIds: citedBlocks ?? [],
                  defaultMode: 'text',
                  expandable: true,
                  flat: true,
                  onSaveBlock: allowed
                    ? async (blockId: string, text: string, type: string) => {
                        const revision = row?.revision ?? 0
                        const draft = setType(
                          setText(toDraft(page, revision), blockId, text),
                          blockId,
                          type,
                        )
                        const res = await onSave(toLayoutBody(draft))
                        return res.saved
                      }
                    : undefined,
                  onDeleteBlock: allowed
                    ? async (blockId: string) => {
                        const revision = row?.revision ?? 0
                        const draft = removeBlock(toDraft(page, revision), blockId)
                        const res = await onSave(toLayoutBody(draft))
                        return res.saved
                      }
                    : undefined,
                  region,
                  regionBusy,
                  regionError,
                  regionTexts,
                  onSelectRegion,
                  onDismissRegion,
                  onAddRegionBlock: allowed
                    ? async (text: string, type: string, box: RegionBox) => {
                        const revision = row?.revision ?? 0
                        const draft = insertRegionBlock(
                          toDraft(page, revision),
                          `${page.index}:${box.y0}:${Date.now()}`,
                          type,
                          text,
                          box,
                        )
                        const res = await onSave(toLayoutBody(draft))
                        return res.saved
                      }
                    : undefined,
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
