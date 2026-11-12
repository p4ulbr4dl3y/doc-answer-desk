import type { RefObject } from 'react'

import type { CorrectionPage, Page, PageLayoutBody, PageReading } from '@/api/types'
import type { CorrectionResult } from '@/components/PageEditor'
import type { ViewMode } from '@/components/DocumentView'
import type { DraftBlock } from '@/lib/corrections'
import type { Block } from '@/lib/document'
import type { RegionBox } from '@/lib/region'

import { PageDoubt } from '@/components/PageDoubt'

import { PageMark } from './parts'
import { PageText } from './PageText'

export type PageRow = { page: Page; blocks: Block[]; reading?: PageReading }

export type PageEditing = {
  /** `ingest` on this token — without it there is nothing to offer. */
  allowed: boolean
  editing: number | null
  targetBlockId?: string | null
  correctionsByPage: Map<number, CorrectionPage>
  saving: boolean
  restoring: boolean
  rereading: boolean
  /** What reading the page again is called here: the thorough reading where there is one. */
  rereadLabel?: string
  rereadTitle?: string
  seed: { index: number; blocks: DraftBlock[] } | null
  query: string
  /**
   * The blocks the citation that opened this page was built from. They are marked on the
   * page the reader landed on, so the passage they came to check is visible without being
   * hunted for: a citation names a page and a fragment, and the fragment is a block.
   */
  citedBlocks?: readonly string[]
  mode: ViewMode
  scanAvailable: boolean
  documentId: string
  onModeChange: (mode: ViewMode) => void
  onOpenEditor: (index: number, blockId?: string) => void
  onSave: (index: number, body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  onReload: () => void
  onRestore: (index: number) => (() => Promise<void>) | undefined
  onReread: (index: number) => () => Promise<void>
  isDirty?: boolean
  onDirtyChange?: (dirty: boolean) => void
  leaveGuard?: { confirm: () => void; cancel: () => void } | null
  onRegisterSave?: (fn: (() => Promise<void>) | null) => void
  onSaveCurrent?: () => Promise<void>
  region?: { index: number; box: RegionBox } | null
  regionBusy?: boolean
  regionError?: unknown
  regionTexts?: readonly string[]
  onReadRegion?: (index: number, box: RegionBox) => void
  onDismissRegion?: () => void
}

/**
 * The document as a column of sheets.
 *
 * Every page keeps its own id (`page-N`) and the anchor for its own line, because a
 * citation and a skip link both land on a page, not on the scroll position that happens to
 * hold it.
 */
export function ReadingList({
  pages,
  multiPage,
  editing,
  listRef,
}: {
  pages: PageRow[]
  multiPage: boolean
  editing: PageEditing
  listRef: RefObject<HTMLOListElement | null>
}) {
  return (
    <ol ref={listRef} id="doc-start" tabIndex={-1} className="reading-list w-full space-y-5">
      {pages.map(({ page, blocks, reading }) => {
        const row = editing.correctionsByPage.get(page.index)
        const revision = row?.revision ?? 0
        const reasons = row?.reasons ?? []
        const hasDoubtOrRevision = revision > 0 || reasons.length > 0
        const showMark = (multiPage || hasDoubtOrRevision) && editing.editing !== page.index
        const scanBleed =
          editing.mode === 'scan' &&
          editing.scanAvailable &&
          blocks.length > 0 &&
          editing.editing !== page.index

        return (
          <li
            key={page.index}
            id={`page-${page.index}`}
            data-page-index={page.index}
            /* A page range is not a reading surface for a side rail: nothing to tab into,
               but a skip link can land here. */
            tabIndex={-1}
            className={`group/page page-sheet scroll-mt-16 md:scroll-mt-28 ${scanBleed ? 'page-sheet-scan' : ''}`}
          >
            {showMark ? (
              <PageMark
                index={page.index}
                reading={reading}
                bleed={scanBleed}
                action={
                  hasDoubtOrRevision ? (
                    <PageDoubt reasons={reasons} revision={revision} className="mb-0" />
                  ) : undefined
                }
              />
            ) : null}
            <PageText
              page={page}
              blocks={blocks}
              row={row}
              allowed={editing.allowed}
              editing={editing.editing === page.index}
              targetBlockId={editing.editing === page.index ? editing.targetBlockId : undefined}
              saving={editing.saving}
              restoring={editing.restoring}
              rereading={editing.rereading}
              rereadLabel={editing.rereadLabel}
              seed={editing.seed?.index === page.index ? editing.seed.blocks : undefined}
              query={editing.query}
              citedBlocks={
                editing.citedBlocks && editing.citedBlocks.length > 0
                  ? editing.citedBlocks
                  : undefined
              }
              mode={editing.mode}
              scanAvailable={editing.scanAvailable}
              documentId={editing.documentId}
              line={true}
              onModeChange={editing.onModeChange}
              onEdit={() => editing.onOpenEditor(page.index)}
              onSave={(body) => editing.onSave(page.index, body)}
              onCancel={editing.onCancel}
              onReload={editing.onReload}
              onRestore={editing.onRestore(page.index)}
              onReread={editing.onReread(page.index)}
              onDirtyChange={editing.editing === page.index ? editing.onDirtyChange : undefined}
              onRegisterSave={editing.editing === page.index ? editing.onRegisterSave : undefined}
              hideBottomActions={true}
              region={editing.region?.index === page.index ? editing.region.box : null}
              regionBusy={editing.region?.index === page.index ? editing.regionBusy : false}
              regionError={editing.region?.index === page.index ? editing.regionError : null}
              regionTexts={editing.region?.index === page.index ? editing.regionTexts : []}
              onSelectRegion={
                editing.allowed && editing.editing === null && editing.onReadRegion
                  ? (box) => editing.onReadRegion?.(page.index, box)
                  : undefined
              }
              onDismissRegion={editing.onDismissRegion}
            />
          </li>
        )
      })}
    </ol>
  )
}
