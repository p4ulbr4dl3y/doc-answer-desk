import { useEffect } from 'react'
import type {
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
  RefObject,
} from 'react'

import { CloseButton } from '@/components/ui'
import { PageDoubt } from '@/components/PageDoubt'
import { ScanPage } from '@/components/ScanPage'
import { trapTab } from '@/lib/dom'
import type { RegionBox } from '@/lib/region'
import {
  toDraft,
  toLayoutBody,
  setText,
  setType,
  removeBlock,
  insertRegionBlock,
} from '@/lib/corrections'

import { PageMark } from './parts'
import { PageText } from './PageText'
import type { PageEditing, PageRow } from './ReadingList'

/** What a divider between the panes answers to: a drag, the arrow keys, a double click. */
export type Divider = {
  start: (event: ReactPointerEvent<HTMLDivElement>) => void
  move: (event: ReactPointerEvent<HTMLDivElement>) => void
  end: (event: ReactPointerEvent<HTMLDivElement>) => void
  key: (event: ReactKeyboardEvent<HTMLDivElement>) => void
  reset: () => void
}

/**
 * The comparison: every page twice, once as text and once as a scan.
 *
 * The panes are their own scroll windows on a wide screen, so their height is measured
 * from the document rather than taken as a fraction of the window — a fraction ignores how
 * much room the head took and leaves the page itself with a third scrollbar. On a phone
 * they stack and fill the screen, and the drag handle between them is the only divider.
 *
 * Each arrangement has its own divider and its own ratio: stacked panes share a height,
 * panes side by side share a width. Only one of the two handles is ever on screen.
 */
export function SplitPanes({
  pages,
  multiPage,
  editing,
  title,
  documentId,
  activeBlockIds,
  region,
  regionBusy,
  regionError,
  regionTexts,
  splitRef,
  textPaneRef,
  scanPaneRef,
  paneRoom,
  paneCancel,
  splitRatio,
  columnRatio,
  rowDivider,
  columnDivider,
  textMore,
  scanMore,
  minSplit,
  maxSplit,
  onExit,
  onReadRegion,
  onDismissRegion,
}: {
  pages: PageRow[]
  multiPage: boolean
  editing: PageEditing
  title: string
  documentId: string
  activeBlockIds: string[]
  region: { index: number; box: RegionBox } | null
  regionBusy: boolean
  regionError: unknown
  regionTexts: string[]
  splitRef: RefObject<HTMLDivElement | null>
  textPaneRef: RefObject<HTMLDivElement | null>
  scanPaneRef: RefObject<HTMLDivElement | null>
  paneRoom: number | null
  paneCancel: number
  splitRatio: number
  columnRatio: number
  rowDivider: Divider
  columnDivider: Divider
  textMore: boolean
  scanMore: boolean
  minSplit: number
  maxSplit: number
  onExit: () => void
  onReadRegion: (index: number, box: RegionBox) => void
  onDismissRegion: () => void
}) {
  // Below `lg` the comparison covers the page; Tab must stay in the surface the reader is
  // looking at, as it does in a sheet. Above `lg` the panes sit in the page and Tab is free.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key !== 'Tab') return
      if (!window.matchMedia('(max-width: 63.99rem)').matches) return
      trapTab(event, splitRef.current)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [splitRef])

  return (
    <div
      ref={splitRef}
      id="doc-start"
      tabIndex={-1}
      role="group"
      aria-label="Сравнение текста и скана"
      // The columns are read only by the grid; stacked, the panes are a flex column and
      // the template is inert. `minmax(0, …)` so a wide table cannot push the divider.
      style={{
        gridTemplateColumns: `minmax(0, ${columnRatio}fr) auto minmax(0, ${1 - columnRatio}fr)`,
        marginBottom: paneRoom === null ? undefined : paneCancel,
      }}
      className="fixed inset-0 z-40 flex flex-col overscroll-none bg-paper lg:static lg:z-auto lg:grid lg:bg-transparent"
    >
      <div className="flex shrink-0 items-center gap-2 border-b border-rule px-3 pb-2 pt-[calc(env(safe-area-inset-top)+0.5rem)] lg:hidden">
        <p className="min-w-0 flex-1 truncate text-small font-medium text-ink" title={title}>
          {title}
          <span className="text-ink-faint"> · сравнение</span>
        </p>
        <CloseButton label="Выйти из сравнения" onClick={onExit} />
      </div>
      {/* `none`, not `contain`: iOS still rubber-bands the pane itself, and the bounce
          opens a gap between the sheet and the pane edge. */}
      <div
        ref={textPaneRef}
        data-pane="text"
        style={{ flexGrow: splitRatio, height: paneRoom ?? undefined }}
        className={`min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-none p-3 lg:col-start-1 lg:h-[70dvh] lg:flex-none lg:p-0 ${textMore ? 'scroll-shade' : ''}`}
      >
        {pages.map(({ page, blocks, reading }) => {
          const row = editing.correctionsByPage.get(page.index)
          const revision = row?.revision ?? 0
          const reasons = row?.reasons ?? []
          const hasDoubtOrRevision = revision > 0 || reasons.length > 0
          const showMark = (multiPage || hasDoubtOrRevision) && editing.editing !== page.index

          return (
            <section
              key={page.index}
              id={`text-page-${page.index}`}
              data-page-index={page.index}
              className="group/page page-sheet page-sheet-tight scroll-mt-16"
            >
              {showMark ? (
                <PageMark
                  index={page.index}
                  reading={reading}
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
                citedBlocks={editing.citedBlocks}
                mode="text"
                scanAvailable={false}
                documentId={documentId}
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
              />
            </section>
          )
        })}
      </div>
      <div
        role="separator"
        aria-orientation="horizontal"
        aria-label="Изменить высоту панелей"
        aria-valuemin={minSplit * 100}
        aria-valuemax={maxSplit * 100}
        aria-valuenow={Math.round(splitRatio * 100)}
        tabIndex={0}
        onPointerDown={rowDivider.start}
        onPointerMove={rowDivider.move}
        onPointerUp={rowDivider.end}
        onPointerCancel={rowDivider.end}
        onKeyDown={rowDivider.key}
        onDoubleClick={rowDivider.reset}
        className="group flex h-7 shrink-0 cursor-row-resize touch-none items-center justify-center border-y border-rule bg-paper lg:hidden"
      >
        <span
          aria-hidden="true"
          className="h-0.5 w-9 bg-rule-strong transition-colors duration-150 ease-out-quick hoverable:group-hover:bg-ink-faint"
        />
      </div>
      {/* The gap between the columns is the handle: as wide as the gap was, so the panes
          keep their distance and the whole strip between them can be grabbed. */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Изменить ширину панелей"
        aria-valuemin={minSplit * 100}
        aria-valuemax={maxSplit * 100}
        aria-valuenow={Math.round(columnRatio * 100)}
        tabIndex={0}
        title="Потяните, чтобы изменить ширину; двойной щелчок — поровну"
        onPointerDown={columnDivider.start}
        onPointerMove={columnDivider.move}
        onPointerUp={columnDivider.end}
        onPointerCancel={columnDivider.end}
        onKeyDown={columnDivider.key}
        onDoubleClick={columnDivider.reset}
        className="group hidden w-3 cursor-col-resize touch-none items-center justify-center lg:col-start-2 lg:flex"
      >
        <span
          aria-hidden="true"
          className="h-9 w-0.5 bg-rule-strong transition-colors duration-150 ease-out-quick hoverable:group-hover:bg-ink-faint group-active:bg-ink-faint"
        />
      </div>
      <div
        ref={scanPaneRef}
        data-pane="scan"
        style={{ flexGrow: 1 - splitRatio, height: paneRoom ?? undefined }}
        className={`min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-none p-3 pb-[calc(env(safe-area-inset-bottom)+0.75rem)] lg:col-start-3 lg:h-[70dvh] lg:flex-none lg:p-0 ${scanMore ? 'scroll-shade' : ''}`}
      >
        {pages.map(({ page }) => {
          const row = editing.correctionsByPage.get(page.index)
          const revision = row?.revision ?? 0
          const reasons = row?.reasons ?? []
          const hasDoubtOrRevision = revision > 0 || reasons.length > 0
          const showMark = (multiPage || hasDoubtOrRevision) && editing.editing !== page.index

          return (
            <section
              key={page.index}
              id={`scan-page-${page.index}`}
              data-page-index={page.index}
              className="group/page page-sheet page-sheet-scan scroll-mt-16"
            >
              {showMark ? (
                <PageMark
                  index={page.index}
                  bleed
                  tight
                  action={
                    hasDoubtOrRevision ? (
                      <PageDoubt reasons={reasons} revision={revision} className="mb-0" />
                    ) : undefined
                  }
                />
              ) : null}
              <ScanPage
                documentId={documentId}
                page={page}
                expandable
                flat
                stickyOffset="pane"
                activeBlockIds={activeBlockIds}
                scrollToActive={false}
                region={region?.index === page.index ? region.box : null}
                regionBusy={region?.index === page.index ? regionBusy : false}
                regionError={region?.index === page.index ? regionError : null}
                regionTexts={region?.index === page.index ? regionTexts : []}
                onSelectRegion={
                  editing.allowed && editing.editing === null
                    ? (box) => onReadRegion(page.index, box)
                    : undefined
                }
                onDismissRegion={onDismissRegion}
                onAddRegionBlock={
                  editing.allowed
                    ? async (text, type, box) => {
                        const revision = editing.correctionsByPage.get(page.index)?.revision ?? 0
                        const draft = insertRegionBlock(
                          toDraft(page, revision),
                          `${page.index}:${box.y0}:${Date.now()}`,
                          type,
                          text,
                          box,
                        )
                        const res = await editing.onSave(page.index, toLayoutBody(draft))
                        return res.saved
                      }
                    : undefined
                }
                onSaveBlock={
                  editing.allowed
                    ? async (blockId, text, type) => {
                        const revision = editing.correctionsByPage.get(page.index)?.revision ?? 0
                        const draft = setType(
                          setText(toDraft(page, revision), blockId, text),
                          blockId,
                          type,
                        )
                        const res = await editing.onSave(page.index, toLayoutBody(draft))
                        return res.saved
                      }
                    : undefined
                }
                onDeleteBlock={
                  editing.allowed
                    ? async (blockId) => {
                        const revision = editing.correctionsByPage.get(page.index)?.revision ?? 0
                        const draft = removeBlock(toDraft(page, revision), blockId)
                        const res = await editing.onSave(page.index, toLayoutBody(draft))
                        return res.saved
                      }
                    : undefined
                }
              />
            </section>
          )
        })}
      </div>
    </div>
  )
}
