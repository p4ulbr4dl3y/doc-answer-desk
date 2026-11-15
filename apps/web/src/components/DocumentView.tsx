import { useState } from 'react'
import type { ReactElement } from 'react'

import { pageHasNoRaster, usePageRaster } from '@/api/queries'
import type { Page } from '@/api/types'
import type { Block } from '@/lib/document'
import type { RegionBox } from '@/lib/region'

import { TextBlocks } from './blocks'
import { ScanPage } from './ScanPage'
import { HOVER_STEP } from './button'

export type ViewMode = 'text' | 'scan' | 'split'

export type PageScan = {
  documentId: string
  page: Page
  /** Blocks named by the citation that opened this page; empty means no highlight. */
  blockIds?: readonly string[]
  defaultMode?: ViewMode
  /** The page screen opens the scan in a zooming viewer; a dock keeps its own size. */
  expandable?: boolean
  /** Inside a page sheet the scan needs no frame of its own. */
  flat?: boolean
  stickyOffset?: 'pane' | 'window'
  onSaveBlock?: (blockId: string, text: string, type: string) => Promise<boolean>
  onDeleteBlock?: (blockId: string) => Promise<boolean>
  region?: RegionBox | null
  regionBusy?: boolean
  regionError?: unknown
  regionTexts?: readonly string[]
  onSelectRegion?: (box: RegionBox) => void
  onAddRegionBlock?: (text: string, type: string, box: RegionBox) => Promise<boolean>
  onDismissRegion?: () => void
}

const VIEW_MODES: readonly { value: ViewMode; label: string }[] = [
  { value: 'text', label: 'Текст' },
  { value: 'scan', label: 'Скан' },
  { value: 'split', label: 'Скан и текст' },
]

export function ViewSwitch({
  mode,
  onChange,
}: {
  mode: ViewMode
  onChange: (mode: ViewMode) => void
}) {
  return (
    <div
      role="group"
      aria-label="Как показать страницу"
      className="mb-2 inline-flex rounded-control border border-rule-strong bg-sheet p-0.5 text-caption"
    >
      {VIEW_MODES.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={mode === option.value}
          onClick={() => onChange(option.value)}
          className={`inline-flex min-h-11 items-center rounded-control px-3 transition-colors duration-150 ease-out-quick md:min-h-7 md:px-2 ${
            mode === option.value
              ? 'bg-ink text-sheet'
              : `text-ink-soft can-hover:${HOVER_STEP} can-hover:text-ink`
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

/**
 * A canonical page in whichever form the reader asked for. Text is the default because it
 * is searchable and cheap; a scan is the evidence, not the interface. `mode` is optional:
 * a screen that shows many pages keeps one switch above the list and passes the mode down,
 * while a single page in a dock owns its own switch.
 *
 * The layout follows the column the page is in, not the window: a 352px dock must stack
 * text and scan even on a 1440px screen. Stacked, the scan comes first - a citation opens
 * the dock to show the pixels, and the quoted text is already above it.
 */
export function DocumentView({
  blocks,
  query,
  scan,
  activeBlockIds,
  mode,
  onModeChange,
  emptyText,
}: {
  blocks: Block[]
  query: string
  scan?: PageScan | undefined
  /**
   * The blocks a citation names. They are marked in the text as well as in the scan: the
   * text is the default view, so a page opened from a citation that highlighted only the
   * scan showed nothing at all until the reader switched to it.
   */
  activeBlockIds?: readonly string[]
  mode?: ViewMode
  onModeChange?: (mode: ViewMode) => void
  emptyText?: ReactElement
}) {
  const text =
    blocks.length === 0 && emptyText ? (
      emptyText
    ) : (
      <TextBlocks blocks={blocks} query={query} activeBlockIds={activeBlockIds} />
    )
  // A page with nothing to switch to does not mount the switch's machinery: the text
  // path stays hook-free, so a screen that shows fifty pages asks one question about one
  // of them, not fifty.
  if (!scan) return text
  return <PagedText text={text} scan={scan} controlled={mode} onModeChange={onModeChange} />
}

/**
 * The page with its switch. The raster is asked about before anything is drawn: a page
 * added as text has no image, and "Скан" would only report its own absence.
 */
function PagedText({
  text,
  scan,
  controlled,
  onModeChange,
}: {
  text: ReactElement
  scan: PageScan
  controlled: ViewMode | undefined
  onModeChange: ((mode: ViewMode) => void) | undefined
}) {
  const [own, setOwn] = useState<ViewMode>(scan.defaultMode ?? 'text')
  const raster = usePageRaster(scan.documentId, scan.page.index)
  if (raster.isError && pageHasNoRaster(raster.error)) return text

  const mode = controlled ?? own
  const setMode = onModeChange ?? setOwn
  // Until the raster is known to exist the page stays text: a split that resolves into
  // one column is a jump the reader did not ask for.
  const shown: ViewMode = raster.isSuccess ? mode : 'text'

  return (
    // The layout follows the column the page is in, not the window: a 352px dock must
    // stack text and scan even on a 1440px screen.
    <div className="@container">
      {onModeChange === undefined && raster.isSuccess ? (
        <ViewSwitch mode={mode} onChange={setMode} />
      ) : null}
      {shown === 'text' ? text : null}
      {shown === 'scan' ? (
        <ScanPage
          documentId={scan.documentId}
          page={scan.page}
          activeBlockIds={scan.blockIds ?? []}
          expandable={scan.expandable}
          flat={scan.flat}
          stickyOffset={scan.stickyOffset}
          onSaveBlock={scan.onSaveBlock}
          onDeleteBlock={scan.onDeleteBlock}
          region={scan.region}
          regionBusy={scan.regionBusy}
          regionError={scan.regionError}
          regionTexts={scan.regionTexts}
          onSelectRegion={scan.onSelectRegion}
          onAddRegionBlock={scan.onAddRegionBlock}
          onDismissRegion={scan.onDismissRegion}
        />
      ) : null}
      {shown === 'split' ? (
        <div className="grid gap-3 @min-[26rem]:grid-cols-2">
          <div className="min-w-0 @max-[26rem]:order-2">{text}</div>
          <div className="@max-[26rem]:order-1">
            <ScanPage
              documentId={scan.documentId}
              page={scan.page}
              activeBlockIds={scan.blockIds ?? []}
              expandable={scan.expandable}
              flat={scan.flat}
              stickyOffset={scan.stickyOffset}
              onSaveBlock={scan.onSaveBlock}
              onDeleteBlock={scan.onDeleteBlock}
              region={scan.region}
              regionBusy={scan.regionBusy}
              regionError={scan.regionError}
              regionTexts={scan.regionTexts}
              onSelectRegion={scan.onSelectRegion}
              onAddRegionBlock={scan.onAddRegionBlock}
              onDismissRegion={scan.onDismissRegion}
            />
          </div>
        </div>
      ) : null}
    </div>
  )
}
