import type { RefObject } from 'react'

import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import type { CorrectionResult } from '@/components/PageEditor'
import type { ViewMode } from '@/components/DocumentView'
import type { DraftBlock } from '@/lib/corrections'
import type { Block } from '@/lib/document'

import { PageEdit, PageMark } from './parts'
import { PageText } from './PageText'

export type PageRow = { page: Page; blocks: Block[] }

export type PageEditing = {
  /** `ingest` on this token — without it there is nothing to offer. */
  allowed: boolean
  editing: number | null
  correctionsByPage: Map<number, CorrectionPage>
  saving: boolean
  restoring: boolean
  rereading: boolean
  seed: { index: number; blocks: DraftBlock[] } | null
  query: string
  /**
   * The blocks a citation named, so the page that answers it is marked. The server puts
   * `block_ids` on every citation (ADR-0035); a session recorded before the field existed
   * carries none, and the page is then simply not highlighted.
   */
  citedBlocks: readonly string[]
  mode: ViewMode
  scanAvailable: boolean
  documentId: string
  onModeChange: (mode: ViewMode) => void
  onOpenEditor: (index: number) => void
  onSave: (index: number, body: PageLayoutBody) => Promise<CorrectionResult>
  onCancel: () => void
  onReload: () => void
  onRestore: (index: number) => (() => Promise<void>) | undefined
  onReread: (index: number) => () => Promise<void>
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
    <ol ref={listRef} id="doc-start" tabIndex={-1} className="w-full space-y-5">
      {pages.map(({ page, blocks }) => (
        <li
          key={page.index}
          id={`page-${page.index}`}
          data-page-index={page.index}
          /* A page range is not a reading surface for a side rail: nothing to tab into,
             but a skip link can land here. */
          tabIndex={-1}
          className="group/page page-sheet scroll-mt-16 md:scroll-mt-28"
        >
          {multiPage && editing.editing !== page.index ? (
            <PageMark
              index={page.index}
              action={
                <PageEdit
                  editing={editing}
                  multiPage={multiPage}
                  index={page.index}
                  empty={blocks.length === 0}
                />
              }
            />
          ) : null}
          <PageText
            page={page}
            blocks={blocks}
            row={editing.correctionsByPage.get(page.index)}
            allowed={editing.allowed}
            editing={editing.editing === page.index}
            saving={editing.saving}
            restoring={editing.restoring}
            rereading={editing.rereading}
            seed={editing.seed?.index === page.index ? editing.seed.blocks : undefined}
            query={editing.query}
            citedBlocks={editing.citedBlocks}
            mode={editing.mode}
            scanAvailable={editing.scanAvailable}
            documentId={editing.documentId}
            line={multiPage}
            onModeChange={editing.onModeChange}
            onEdit={() => editing.onOpenEditor(page.index)}
            onSave={(body) => editing.onSave(page.index, body)}
            onCancel={editing.onCancel}
            onReload={editing.onReload}
            onRestore={editing.onRestore(page.index)}
            onReread={editing.onReread(page.index)}
          />
        </li>
      ))}
    </ol>
  )
}
