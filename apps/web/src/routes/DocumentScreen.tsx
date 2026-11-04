import { Link, useNavigate, useParams, useRouter, useSearch } from '@tanstack/react-router'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type {
  FormEvent,
  RefObject,
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
  ReactNode,
} from 'react'

import type { PageLayoutBody } from '@/api/types'
import {
  can,
  useDeleteDocument,
  useMe,
  useDeletePageLayout,
  pageHasNoRaster,
  usePageRaster,
  usePages,
  usePutPageLayout,
  useRecognizeRegion,
  useReindexDocument,
  useRereadDocument,
  useRereadPage,
  useReview,
  useUpdateDocumentMeta,
} from '@/api/queries'
import { ActionsMenu } from '@/components/ActionsMenu'
import { DocumentView, ViewSwitch } from '@/components/DocumentView'
import { PageDoubt } from '@/components/PageDoubt'
import { PageCorrection, PageEditAction } from '@/components/PageCorrection'
import { RegionRead } from '@/components/RegionRead'
import { ReviewPanel } from '@/components/ReviewPanel'
import { ScanPage } from '@/components/ScanPage'
import type { ViewMode } from '@/components/DocumentView'
import { Button, CloseButton, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { doubted, type DraftBlock } from '@/lib/corrections'
import { useDismiss } from '@/hooks/useDismiss'
import type { Block } from '@/lib/document'
import { countHits, pageBlocks, sectionBreak, stripLeadingTitle } from '@/lib/document'
import { documentName, pageLabel, pagesLabel } from '@/lib/format'
import { isTypingTarget } from '@/lib/keys'
import { KEEP_PLACE } from '@/lib/nav'
import type { Panel, PanelSide } from '@/lib/popover'
import { panelAnchor, roomAround } from '@/lib/popover'
import { regionDraft, type RegionBox } from '@/lib/region'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import type { DocumentSearch } from '@/lib/search'
import { CORPUS_PAGE_SIZE, intValue } from '@/lib/search'
import { PANES_MEDIA, paneHeight, panePull } from '@/lib/split'
import { usePageTitle } from '@/hooks/usePageTitle'
import { setScanTone } from '@/lib/theme'
import { useThemeState } from '@/hooks/useTheme'

/**
 * The lamp, for a page read in a dark room.
 *
 * A scan is evidence, so it is never recoloured to match the interface: the strongest thing
 * on offer is a dimmer, warmer page, and only when the reader asks for it. It appears next
 * to the view switch, because that is the moment a scan is on screen, and it is one control
 * for the whole document rather than one per page.
 */
function ScanLampToggle() {
  const { tone } = useThemeState()
  const lit = tone === 'lamp'
  return (
    <button
      type="button"
      aria-pressed={lit}
      title={lit ? 'Показать скан как отсканирован' : 'Приглушить скан для тёмной комнаты'}
      onClick={() => setScanTone(lit ? 'paper' : 'lamp')}
      className={`mb-2 inline-flex min-h-11 items-center gap-1.5 rounded-control border border-rule-strong px-2 text-caption transition-colors duration-150 ease-out-quick md:min-h-7 ${
        lit ? 'bg-ink text-sheet' : 'bg-sheet text-ink-soft can-hover:text-ink'
      }`}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        className="size-3.5"
        aria-hidden="true"
      >
        <path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9V16h7v-2.1A6 6 0 0 0 12 3Z" />
      </svg>
      Лампа
    </button>
  )
}

/**
 * Where a popover hangs: the offset that lines its right edge up with the control that
 * opened it, the width that keeps it inside the toolbar, and how much room that control has
 * before the window's edge. Measured on open and again on resize — a toolbar that wraps
 * moves its own triggers, and a panel that hung off a wrapped trigger would leave the screen
 * on the side its control sits on.
 */
function usePanelAnchor(
  trigger: RefObject<HTMLButtonElement | null>,
  open: boolean,
  ideal = 352,
): { offset: number; width: number; panel: Panel } {
  const [anchor, setAnchor] = useState<{ offset: number; width: number; panel: Panel }>({
    offset: 0,
    width: ideal,
    panel: { side: 'down' as PanelSide, size: 0 },
  })
  useLayoutEffect(() => {
    if (!open) return
    const measure = () => {
      const node = trigger.current
      const row = node?.parentElement
      if (!node || !row) return
      const rect = node.getBoundingClientRect()
      // The toolbar row is only as wide as its buttons; the panel may use the masthead.
      const box = (node.closest('header') ?? row).getBoundingClientRect()
      setAnchor({ ...panelAnchor(rect, box, window.innerWidth, ideal), panel: roomAround(rect) })
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [open, ideal, trigger])
  return anchor
}

function PageJumpForm({
  current,
  pageCount,
  onSubmit,
}: {
  current?: number
  pageCount: number
  onSubmit: (index: number) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const page = intValue(new FormData(event.currentTarget).get('page'), { min: 1 })
    // An empty or past-the-end box is not a place in this document: the form stays open
    // rather than sending the reader to a page that does not exist.
    if (page === undefined || page > pageCount) return
    onSubmit(page - 1)
  }

  return (
    /* One knob and one act, in the manners of the settings popover: what it is on the left,
       what it is set to on the right, the act under both. The field was `flex-1` of the whole
       panel and held «1» in 150 px of box, with «из 36» parked far from the number it belongs
       to — a form that spends its width on the empty part of a box. */
    <form onSubmit={submit} className="space-y-2">
      <label className="flex items-center justify-between gap-3">
        <span className="text-small text-ink-soft">Страница</span>
        <span className="flex items-center gap-2">
          <input
            name="page"
            type="number"
            min={1}
            max={pageCount}
            inputMode="numeric"
            autoFocus
            defaultValue={current === undefined ? '' : current + 1}
            placeholder="1"
            className="field numeric w-16 px-2 text-center font-mono [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
          />
          <span className="numeric font-mono text-caption text-ink-faint">из {pageCount}</span>
        </span>
      </label>
      {/* Not «Перейти»: the masthead already carries a button with that word for a different
          act, and two controls on one screen must not answer to one name. */}
      <Button type="submit" variant="secondary" size="sm" className="w-full">
        Открыть
      </Button>
    </form>
  )
}

/**
 * The folio sits on the text's axis, not on the sheet's: a page number pinned to the paper
 * edge while the column is centred reads as a mistake, and the rule under it is the
 * column's rule, not the sheet's.
 */
/**
 * The page's own line: its number, and whatever can be done to the page. An act on the page
 * stands in the page's line (ADR-0051 in miniature), not in a row of its own above the text:
 * a button between the page's rule and its first paragraph pushed the text down by its own
 * height on every page that had no doubt to report.
 */
function PageMark({ index, action }: { index: number; action?: ReactNode }) {
  return (
    <div className="mx-auto mb-4 flex w-full max-w-measure items-baseline justify-between gap-2 border-b border-rule pb-2">
      <p className="numeric font-mono text-caption uppercase tracking-[0.14em] text-ink-faint">
        {pageLabel(index, index)}
      </p>
      {action}
    </div>
  )
}

/**
 * An empty page says what it is, not what it could be: promising an image on a corpus that
 * has no rasters is the one sentence a reader would check and find false.
 */
function EmptyPageText({ scan }: { scan: boolean }) {
  return (
    <p className="mx-auto w-full max-w-measure text-small text-ink-faint">
      {scan
        ? 'На этой странице нет распознанного текста — только изображение.'
        : 'На этой странице нет распознанного текста.'}
    </p>
  )
}

/**
 * The reading line is just under a pane's top edge. A block that crosses it is the block
 * the reader is looking at, in both the text and the scan.
 */
const READING_LINE = 14

/** Below this many sheets, scrolling reaches every page and a jump form is furniture. */
const PAGE_JUMP_MIN = 4
/**
 * Where the rail's "you are here" sits: a third of the window down, not just under the
 * header. At the header line a section whose heading is already in front of the reader
 * still belongs to the previous one, and the rail lags a page behind the text.
 */
const OUTLINE_LINE_RATIO = 0.4
const OUTLINE_LINE_MAX = 380
/** Below this a list of headings fits under the eye; above it, it needs its own filter. */
const OUTLINE_FILTER_AFTER = 25
/**
 * One map, two containers.
 *
 * The outline is the same 158 entries whether it stands in a column on a wide screen or in
 * a panel on a narrow one, so the row prints the same facts in the same rhythm in both:
 * 28 px under the mouse, 44 on a touch screen, one caption, one gap between a bigger rank
 * and its children. What differs is only what belongs to the container — the column's spine
 * marks the reader's place with a dark segment, the panel's row with the marker wash — and
 * the panel needs no heading because the button that opened it is already named.
 */
const OUTLINE_ROW =
  'flex min-h-11 w-full items-baseline gap-2 py-1 text-left text-caption leading-5 transition-colors md:min-h-7'
const OUTLINE_ROW_IDLE = 'text-ink-soft can-hover:bg-rule/40 can-hover:text-ink'
const OUTLINE_ROW_RAIL = '-ml-px border-l pl-2 pr-1'
const OUTLINE_ROW_PANEL = 'rounded-control px-2'
const OUTLINE_FIELD = 'field min-h-11 px-2 text-small md:min-h-9'
const OUTLINE_EMPTY = 'px-2 py-1 text-small text-ink-faint'
const OUTLINE_GAP = 'mt-3'

const SPLIT_RATIO_KEY = 'ocrrag.split.ratio'
const MIN_SPLIT = 0.3
const MAX_SPLIT = 0.7

type PaneName = 'text' | 'scan'
// The scroll event that follows our own assignment is indistinguishable from a user's
// scroll except by the position it carries, so the expected offset is what marks it.
type ScrollGuard = { current: { pane: PaneName | null; top: number } }

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

function readSplitRatio(): number {
  try {
    const value = Number(window.localStorage.getItem(SPLIT_RATIO_KEY))
    if (Number.isFinite(value) && value >= MIN_SPLIT && value <= MAX_SPLIT) return value
  } catch {
    // Private mode or blocked storage: the default ratio still works for this tab.
  }
  return 0.6
}

function writeSplitRatio(value: number): void {
  try {
    window.localStorage.setItem(SPLIT_RATIO_KEY, String(value))
  } catch {
    // The ratio is a preference, not state the document depends on.
  }
}

/** Block tops grow in document order, so the reading line can be found by bisection. */
function topBlockIndex(blocks: Element[], line: number): number {
  let low = 0
  let high = blocks.length - 1
  let found = 0
  while (low <= high) {
    const middle = (low + high) >> 1
    const block = blocks[middle]
    if ((block?.getBoundingClientRect().top ?? line) <= line) {
      found = middle
      low = middle + 1
    } else {
      high = middle - 1
    }
  }
  return found
}

/**
 * Text and scan have different heights, so proportional scrolling would not keep the same
 * passage together. The block id is the common coordinate: the text block under the
 * reading line names the box on the scan, and the box's own height carries the rest.
 */
function alignPanes(
  source: Element,
  target: Element,
  direction: 'back' | 'forward',
  targetName: PaneName,
  guard: ScrollGuard,
): string | null {
  const blocks = Array.from(source.querySelectorAll('[data-block-id]'))
  if (blocks.length === 0) return null
  const sourceLine = source.getBoundingClientRect().top + READING_LINE

  // The top of a pane is the top of the page. Aligning the first block there would scroll
  // the page's own margin away, so both panes simply start together.
  if (source.scrollTop <= 1) {
    if (target.scrollTop > 1) {
      target.scrollTop = 0
      guard.current = { pane: targetName, top: target.scrollTop }
    }
    return null
  }

  let index = topBlockIndex(blocks, sourceLine)
  // A gap between blocks can put the reading line below the block the bisection found;
  // the block that actually owns the line is the first one whose bottom is still ahead.
  while (index < blocks.length - 1) {
    const block = blocks[index]
    if (block && block.getBoundingClientRect().bottom > sourceLine) break
    index += 1
  }
  const order =
    direction === 'back'
      ? Array.from({ length: index + 1 }, (_, step) => index - step)
      : Array.from({ length: blocks.length - index }, (_, step) => index + step)

  const targetLine = target.getBoundingClientRect().top + READING_LINE
  for (const position of order) {
    const block = blocks[position]
    if (!block) continue
    const id = block.getAttribute('data-block-id')
    if (!id) continue
    // A text block can be a table or a line OCR kept without geometry; try the nearest
    // block that exists on both sides instead of giving up on the scroll.
    const match = target.querySelector(`[data-block-id="${CSS.escape(id)}"]`)
    if (!match) continue
    const rect = block.getBoundingClientRect()
    const fraction = rect.height > 0 ? clamp((sourceLine - rect.top) / rect.height, 0, 1) : 0
    const matchRect = match.getBoundingClientRect()
    const delta = matchRect.top + fraction * matchRect.height - targetLine
    if (Math.abs(delta) > 1) {
      target.scrollTop += delta
      guard.current = { pane: targetName, top: target.scrollTop }
    }
    return id
  }
  return null
}

function visibleBlockId(container: Element | null, line: number): string | null {
  if (!container) return null
  for (const block of container.querySelectorAll('[data-block-id]')) {
    if (block.getBoundingClientRect().bottom > line) {
      return block.getAttribute('data-block-id')
    }
  }
  return null
}

export function DocumentScreen() {
  const { documentId } = useParams({ from: '/corpus/$documentId' })
  const search = useSearch({ from: '/corpus/$documentId' })
  const navigate = useNavigate()
  const router = useRouter()

  const me = useMe()
  const allowed = can(me.data, 'ingest')

  const pages = usePages(documentId, search.page_from, search.page_to)
  // The report is the server's: its rule lives next to the chunker, and its rows carry the
  // revision a correction must echo back. Asking the browser to compute it would put a
  // second copy of the rule on the screen that exists to catch the first one's mistakes.
  const review = useReview(documentId)
  const putLayout = usePutPageLayout(documentId)
  const recognize = useRecognizeRegion(documentId)
  const rereadPage = useRereadPage(documentId)
  const rereadDocument = useRereadDocument(documentId)
  const reindex = useReindexDocument(documentId)
  const restoreLayout = useDeletePageLayout(documentId)
  const remove = useDeleteDocument()

  const pagesRef = useRef<HTMLDivElement>(null)
  const pagesButtonRef = useRef<HTMLButtonElement>(null)
  const outlineButtonRef = useRef<HTMLButtonElement>(null)
  const listRef = useRef<HTMLOListElement | null>(null)
  const textPaneRef = useRef<HTMLDivElement | null>(null)
  const scanPaneRef = useRef<HTMLDivElement | null>(null)
  const guardRef = useRef<{ pane: PaneName | null; top: number }>({ pane: null, top: 0 })
  const activeBlockRef = useRef<string | null>(null)
  const dragRef = useRef<{ startY: number; startRatio: number; height: number } | null>(null)

  const [query, setQuery] = useState('')
  /** One page at a time: a page is the unit a person corrects (ADR-0044). */
  const [editing, setEditing] = useState<number | null>(null)
  /** The rectangle a person drew on the scan and the read that answers it, one page's. */
  const [region, setRegion] = useState<{ index: number; box: RegionBox } | null>(null)
  /** Lines waiting for the editor: they are not on the page until it saves. */
  const [seed, setSeed] = useState<{ index: number; blocks: DraftBlock[] } | null>(null)
  const [hit, setHit] = useState(0)
  // One view mode for the whole document: switching it once should show every page the
  // same way, not leave the reader flipping a switch on each sheet. The mode is tagged
  // with the document it belongs to, so another document starts from text without an
  // effect that resets state after the first paint.
  const [view, setView] = useState<{ id: string; mode: ViewMode }>({ id: documentId, mode: 'text' })
  const viewMode = view.id === documentId ? view.mode : 'text'
  // A split needs the whole width it can get: two narrow columns read worse than one mode
  // at a time, and the outline would take another 14rem from both.
  const comparing = viewMode === 'split'
  // The comparison fills what is left of the window under the head. Measured, because the
  // head is as tall as the document's name and its tools, and because a fraction of the
  // viewport made the page itself scroll by whatever the fraction missed.
  const splitRef = useRef<HTMLDivElement>(null)
  const [paneRoom, setPaneRoom] = useState<number | null>(null)
  const [paneCancel, setPanePull] = useState(0)
  useLayoutEffect(() => {
    if (!comparing) return
    const query = window.matchMedia(PANES_MEDIA)
    const measure = () => {
      // A phone stacks the panes and gives them the whole screen; only the grid measures.
      if (!query.matches) {
        setPaneRoom(null)
        return
      }
      const box = splitRef.current?.getBoundingClientRect()
      if (!box) return
      // The page keeps a strip of padding under its content, and a pane that ignored it
      // would end inside that strip and leave the page scrolled by the difference — so the
      // strip is cancelled (`panePull`) rather than measured away, or it would be a second
      // foot under panes that already have one.
      const page = splitRef.current?.closest('main')
      const pad = page ? Number.parseFloat(getComputedStyle(page).paddingBottom) || 0 : 0
      setPanePull(panePull(pad))
      // From the document, not from the window: the same start whether the reader arrived
      // from the top or from the middle of the document.
      setPaneRoom(paneHeight(box.top + window.scrollY, window.innerHeight))
    }
    measure()
    window.addEventListener('resize', measure)
    query.addEventListener('change', measure)
    return () => {
      window.removeEventListener('resize', measure)
      query.removeEventListener('change', measure)
    }
  }, [comparing])
  // Switching modes is not a jump to the top: keep the block the reader was on. The split
  // text pane is its own scroll container, so its position is set directly; the single
  // sheet scrolls with the page and can use scrollIntoView.
  const setViewMode = (mode: ViewMode) => {
    if (mode === viewMode) return
    const fromSplit = viewMode === 'split'
    const pane = textPaneRef.current
    const line = fromSplit && pane ? pane.getBoundingClientRect().top + READING_LINE : 80
    // At the top there is nothing to preserve, and scrolling the first block to the
    // reading line would hide the page's own top margin.
    const atTop = fromSplit ? (pane?.scrollTop ?? 0) <= 1 : window.scrollY <= 0
    const id = atTop ? null : visibleBlockId(fromSplit ? pane : listRef.current, line)
    setView({ id: documentId, mode })
    if (!id) return
    requestAnimationFrame(() => {
      const next = textPaneRef.current
      if (mode === 'split' && next) {
        const block = next.querySelector(`[data-block-id="${CSS.escape(id)}"]`)
        if (block) {
          next.scrollTop +=
            block.getBoundingClientRect().top - next.getBoundingClientRect().top - READING_LINE
          return
        }
      }
      document.getElementById(`block-${id}`)?.scrollIntoView({ block: 'start' })
    })
  }
  const [splitRatio, setSplitRatio] = useState(readSplitRatio)
  // A pane is a scroll window, and a scroll window says it was cut — otherwise the last
  // line of the page runs into the bottom edge of the screen and reads as a clipped
  // picture rather than as a document with more under it. Two panes, two cuts, one manner.
  const textMore = useMoreBelow(textPaneRef, comparing ? 'split' : null)
  const scanMore = useMoreBelow(scanPaneRef, comparing ? 'split' : null)
  const [activeBlock, setActiveBlock] = useState<string | null>(null)
  const activeBlockIds = useMemo(() => (activeBlock ? [activeBlock] : []), [activeBlock])
  const markActive = useCallback((id: string | null) => {
    if (activeBlockRef.current === id) return
    activeBlockRef.current = id
    setActiveBlock(id)
  }, [])
  const [pagesOpen, setPagesOpen] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  /** A re-read of the whole document costs minutes, so it is asked for in place, twice. */
  const [confirmReread, setConfirmReread] = useState(false)
  const [rereadQueued, setRereadQueued] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [outlineOpen, setOutlineOpen] = useState(false)
  const [outlineFilter, setOutlineFilter] = useState('')
  // A rail of three hundred headings is one control, not three hundred tab stops: the list
  // takes a single stop and the arrows move inside it, like every other list widget.
  const [outlineActive, setOutlineActive] = useState(0)
  // Which heading the reading line is under. A rail of 366 entries that never says where
  // you are is a list of links, not a map.
  const [outlineCurrent, setOutlineCurrent] = useState<string | null>(null)
  /** The page under the reading line, for the jump form's own starting point. */
  const [currentPage, setCurrentPage] = useState(0)
  const outlineRefs = useRef<(HTMLButtonElement | null)[]>([])
  const outlineBoxRef = useRef<HTMLUListElement>(null)
  const outlineRowRef = useRef<HTMLButtonElement | null>(null)
  const outlinePanelRef = useRef<HTMLDivElement>(null)
  const [draft, setDraft] = useState('')
  const rename = useUpdateDocumentMeta()

  useEffect(() => {
    writeSplitRatio(splitRatio)
  }, [splitRatio])

  /** Put the scan where the text is, after the pane heights change or the mode returns. */
  function syncNow() {
    const text = textPaneRef.current
    const scan = scanPaneRef.current
    if (!text || !scan) return
    markActive(alignPanes(text, scan, 'back', 'scan', guardRef))
  }

  function resizeStart(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerType === 'mouse' && event.button !== 0) return
    const text = textPaneRef.current
    const scan = scanPaneRef.current
    const height = (text?.clientHeight ?? 0) + (scan?.clientHeight ?? 0)
    if (height <= 0) return
    dragRef.current = { startY: event.clientY, startRatio: splitRatio, height }
    event.currentTarget.setPointerCapture(event.pointerId)
    event.preventDefault()
  }

  function resizeMove(event: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current
    if (!drag) return
    setSplitRatio(
      clamp(drag.startRatio + (event.clientY - drag.startY) / drag.height, MIN_SPLIT, MAX_SPLIT),
    )
  }

  function resizeEnd(event: ReactPointerEvent<HTMLDivElement>) {
    if (!dragRef.current) return
    dragRef.current = null
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    // 50/50 is the one ratio worth snapping to; every other height is a deliberate drag.
    setSplitRatio((value) => (Math.abs(value - 0.5) < 0.035 ? 0.5 : value))
    requestAnimationFrame(syncNow)
  }

  function resizeKey(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
    event.preventDefault()
    const step = event.shiftKey ? 0.1 : 0.05
    setSplitRatio((value) =>
      clamp(value + (event.key === 'ArrowUp' ? step : -step), MIN_SPLIT, MAX_SPLIT),
    )
    requestAnimationFrame(syncNow)
  }

  const windowed = search.page_from !== undefined && search.page_to !== undefined
  const span = windowed ? (search.page_to ?? 0) - (search.page_from ?? 0) : 0
  const pageCount = pages.data?.page_count ?? 0
  // A one-page document has nothing to page through: the window form, the "whole document"
  // reset and the page arrows would all be controls without a job.
  const multiPage = pageCount > 1
  /*
    A jump form earns its place only when the document is longer than the screen can show
    at once. Under that, the reader is one flick away from any page and the popover has
    exactly one place it could send them — with the count printed above the text anyway.
  */
  const jumpable = pageCount > PAGE_JUMP_MIN
  const pagesAnchor = usePanelAnchor(pagesButtonRef, pagesOpen)
  const outlineAnchor = usePanelAnchor(outlineButtonRef, outlineOpen)

  // The heading the OCR read is the document's own name; the upload's title is usually a
  // file name and belongs in the subtitle, where provenance belongs.
  const name = documentName(
    pages.data ?? {
      document_id: documentId,
      title: '',
      source_name: '',
      source: '',
    },
  )
  const heading = pages.data?.heading?.trim() ?? ''
  const title = heading || name

  /**
   * The canonical pages are the document; the reader renders them as they were OCR'd.
   * The copy of the title the OCR left as the first heading is dropped here, in the page
   * list, not in the render: a page emptied by that copy has to be told apart from a page
   * that never had text, or it renders as a bare sheet with a page number and nothing else.
   */
  const canonical = useMemo(
    () =>
      stripLeadingTitle(
        (pages.data?.pages ?? []).map((page) => ({ page, blocks: pageBlocks(page) })),
        title,
      ),
    [pages.data, title],
  )

  const blocks = useMemo<Block[]>(() => canonical.flatMap((item) => item.blocks), [canonical])

  const hits = useMemo(() => countHits(blocks, query), [blocks, query])

  /**
   * One computation, two readers: the report above the document and the note on each page.
   * If the two were computed apart they could disagree, and a page would be flagged by a
   * rule the list does not know about.
   */
  const corrections = useMemo(() => review.data?.pages ?? [], [review.data])
  /** The server's count of pages a person has already corrected: what a re-read must keep. */
  const correctedCount = review.data?.corrected ?? 0
  const correctionsByPage = useMemo(
    () => new Map(corrections.map((page) => [page.index, page])),
    [corrections],
  )

  /** Write one page and say which revision it became; a refusal is a value, not a throw. */
  async function savePage(index: number, body: PageLayoutBody) {
    try {
      const layout = await putLayout.mutateAsync({ index, body })
      return { saved: true as const, revision: layout.revision }
    } catch (error) {
      return { saved: false as const, error }
    }
  }

  /**
   * Read a rectangle of a scan.
   *
   * One gesture is one act: drawing the box asks the question, so there is no second
   * «прочитать» to press. Nothing is written — the answer waits in `RegionRead` until a
   * person puts it into the editor.
   */
  function readRegion(index: number, box: RegionBox) {
    setSeed(null)
    setRegion({ index, box })
    recognize.mutate({ index, box })
  }

  /** Hand the read lines to the editor of the page they were cut from. */
  function insertRegion(index: number) {
    const blocks = regionDraft(recognize.data?.blocks ?? [], `${index}:${region?.box.y0 ?? 0}`)
    if (blocks.length === 0) return
    setSeed({ index, blocks })
    setEditing(index)
    setRegion(null)
    recognize.reset()
  }

  function closeEditor() {
    setEditing(null)
    setSeed(null)
  }

  /** Open the editor on one page, with no lines borrowed from a region read. */
  function openEditor(index: number) {
    setSeed(null)
    setEditing(index)
  }

  /**
   * The quiet way into the editor of a page the report has nothing to say about.
   *
   * It stands in the page's own line («СТР. 12»), where it costs no height, and returns
   * nothing when there is no line to stand in — a page shown alone keeps its button in the
   * row above the text, because there is no repetition to avoid and one page is not noise.
   * A page with a doubt never reaches this: its button belongs in the row that prints why.
   */
  function pageEdit(index: number, empty: boolean): ReactNode {
    if (!multiPage || !allowed || editing === index) return null
    if (doubted(correctionsByPage.get(index), empty)) return null
    return <PageEditAction index={index} onClick={() => openEditor(index)} quiet />
  }

  /**
   * Read one page again with the engine, in place.
   *
   * The page becomes the machine's new reading; the editor's draft was the old one, so it
   * goes with it — which is why the editor offers this only while the draft is untouched.
   */
  function readAgain(index: number) {
    return async () => {
      await rereadPage.mutateAsync(index)
    }
  }

  /**
   * Hand the whole document back to the engine.
   *
   * A job, not a request: 168 pages cost minutes, and the queue is where a long thing is
   * watched and cancelled. Pages a person corrected are skipped by the server and counted.
   */
  async function readDocumentAgain() {
    try {
      await rereadDocument.mutateAsync()
    } catch {
      // The notice above says why; the question stays open so the answer is not thrown away.
      return
    }
    setConfirmReread(false)
    setRereadQueued(true)
  }

  /** Take a page back to the machine's reading, or nothing when it is already the machine's. */
  function restorePage(index: number) {
    const revision = correctionsByPage.get(index)?.revision ?? 0
    if (revision === 0) return undefined
    return async () => {
      await restoreLayout.mutateAsync({ index, expectedRevision: revision })
      setEditing(null)
    }
  }

  function open(next: DocumentSearch) {
    // A page is a place *inside* the document, not a place of its own: the move replaces the
    // entry, so leaving the document returns to whatever opened it instead of walking back
    // through every page the reader visited.
    void navigate({
      to: '/corpus/$documentId',
      params: { documentId },
      search: next,
      ...KEEP_PLACE,
    })
  }

  function shift(delta: number) {
    if (!windowed) return
    const last = Math.max(0, pageCount - 1)
    const start = Math.min(Math.max(0, (search.page_from ?? 0) + delta), last)
    open({ page_from: start, page_to: Math.min(start + span, last) })
  }

  /**
   * A page is a place in the document. When the whole document is loaded that place is a
   * scroll; when only a window of it is (a citation link, or a document too big to load),
   * it is the window that moves.
   */
  function goToPage(index: number) {
    const last = Math.max(0, pageCount - 1)
    const target = Math.min(Math.max(0, index), last)
    if (!windowed && !pages.isError) {
      scrollToPage(target)
      return
    }
    open({ page_from: target, page_to: Math.min(target + span, last) })
  }

  /**
   * The hit the counter is counting is the one the reader is being sent to, so it is the one
   * that must not look like the other hundred: the rest stay a soft wash and the current one
   * takes the full marker. It is set on the DOM because the search already walks the marks
   * by position — the ordinal is the DOM's, not a second index kept in parallel.
   */
  useEffect(() => {
    if (!searchOpen) return
    const marks = Array.from(document.querySelectorAll<HTMLElement>('[data-hit]'))
    const current = Math.min(hit, Math.max(marks.length - 1, 0))
    marks.forEach((mark, index) => {
      if (index === current) mark.setAttribute('data-hit-current', 'true')
      else mark.removeAttribute('data-hit-current')
    })
  }, [searchOpen, query, hits, hit, canonical])

  function jump(index: number) {
    const marks = document.querySelectorAll<HTMLElement>('[data-hit]')
    if (marks.length === 0) return
    const next = ((index % marks.length) + marks.length) % marks.length
    marks[next]?.scrollIntoView({ block: 'center', inline: 'center' })
    setHit(next)
  }

  /**
   * A split shows every page twice, once as text and once as a scan, and the two panes
   * scroll on their own. Moving to a page therefore means moving each copy; the text copy
   * is the one that tells us where the reader is, because it is the one they read.
   */
  function pageCards(): HTMLElement[] {
    const seen = new Set<string>()
    return Array.from(document.querySelectorAll<HTMLElement>('[data-page-index]')).filter(
      (card) => {
        const index = card.dataset.pageIndex ?? ''
        if (seen.has(index)) return false
        seen.add(index)
        return true
      },
    )
  }

  function scrollToPage(index: number, behavior: ScrollBehavior = 'smooth') {
    document
      .querySelectorAll<HTMLElement>(`[data-page-index="${index}"]`)
      .forEach((card) => card.scrollIntoView({ block: 'start', behavior }))
  }

  // A citation link points at a page window, which may start far down the document. One
  // frame after the commit the router has stopped scrolling and the first page can be put
  // under the sticky toolbar.
  useEffect(() => {
    if (search.page_from === undefined) return
    const frame = requestAnimationFrame(() => scrollToPage(search.page_from ?? 0, 'auto'))
    return () => cancelAnimationFrame(frame)
  }, [search.page_from, search.page_to, pages.data])

  // A new query starts from its first match, not from wherever the reader was.
  useEffect(() => {
    if (query.trim().length < 2) return
    const frame = requestAnimationFrame(() => jump(0))
    return () => cancelAnimationFrame(frame)
  }, [query])

  // J/K and the arrows move one page at a time. A window is only what is loaded, so the
  // window moves; the whole document is already on screen, so scrolling is enough.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (isTypingTarget(event.target)) return
      const forward = event.key === 'j' || event.key === 'J' || event.key === 'ArrowRight'
      const back = event.key === 'k' || event.key === 'K' || event.key === 'ArrowLeft'
      if (!forward && !back) return

      if (windowed) {
        const last = Math.max(0, pageCount - 1)
        const start = Math.min(Math.max(0, (search.page_from ?? 0) + (forward ? 1 : -1)), last)
        void navigate({
          to: '/corpus/$documentId',
          params: { documentId },
          search: { page_from: start, page_to: Math.min(start + span, last) },
          // A page is a place inside the document, reached the same way by key and by click.
          ...KEEP_PLACE,
        })
        return
      }

      const cards = pageCards()
      if (cards.length === 0) return
      let current = -1
      cards.forEach((card, index) => {
        if (card.getBoundingClientRect().top <= 120) current = index
      })
      const target = cards[Math.min(cards.length - 1, Math.max(0, current + (forward ? 1 : -1)))]
      if (target?.dataset.pageIndex) scrollToPage(Number(target.dataset.pageIndex))
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [windowed, span, pageCount, search.page_from, search.page_to, documentId, navigate])

  // The scan is a map of the text, not a second document to keep in sync by hand. Scrolling
  // either pane moves the other to the same block; the guard stops the programmatic scroll
  // from bouncing back as if the reader had done it.
  useEffect(() => {
    if (!comparing) return
    const text = textPaneRef.current
    const scan = scanPaneRef.current
    if (!text || !scan) return
    const textPane = text
    const scanPane = scan
    let frame = 0
    let source: PaneName | null = null

    function schedule(from: PaneName) {
      const guard = guardRef.current
      const pane = from === 'text' ? textPane : scanPane
      if (guard.pane === from && Math.abs(pane.scrollTop - guard.top) < 1) return
      source = from
      if (frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        const current = source
        source = null
        if (!current) return
        const id =
          current === 'text'
            ? alignPanes(textPane, scanPane, 'back', 'scan', guardRef)
            : alignPanes(scanPane, textPane, 'forward', 'text', guardRef)
        markActive(id)
      })
    }

    const onText = () => schedule('text')
    const onScan = () => schedule('scan')
    textPane.addEventListener('scroll', onText, { passive: true })
    scanPane.addEventListener('scroll', onScan, { passive: true })
    const initial = requestAnimationFrame(() => {
      markActive(alignPanes(textPane, scanPane, 'back', 'scan', guardRef))
    })
    return () => {
      cancelAnimationFrame(frame)
      cancelAnimationFrame(initial)
      textPane.removeEventListener('scroll', onText)
      scanPane.removeEventListener('scroll', onScan)
    }
  }, [comparing, canonical, markActive])

  // The heading the OCR read is the document's own name; the upload's title is usually a
  // A page number is a way to move through a document, not a fact about a one-page one.
  // The stored file name is not a subtitle: the reader is already inside the document, and
  // `ecology__mnr-gov-ru__2026-04-006189c2.pdf` under the heading says nothing they can use.
  // It stays reachable through the actions, where it is a copy, not a caption.
  const source = pages.data?.source_name?.trim() ?? ''
  const subtitle = multiPage ? pagesLabel(0, pageCount - 1) : ''
  // No heading, no title, only a stored file: the name on screen is a key, so it is set
  // in mono. Serif is the document's own words; mono is ours.
  const fromFile = !heading && Boolean(source) && name !== 'Документ без названия'

  /**
   * The headings the OCR kept: a way into a long document that is not a page number.
   * Nothing is dropped or reordered — a repeated section name is the document repeating
   * itself, and a rail that silently edited the list would be lying about the file. The
   * filter is what makes three hundred entries usable.
   */
  const outline = useMemo(() => {
    const items = canonical.flatMap(({ page, blocks: pageContent }) =>
      pageContent.flatMap((block) =>
        block.kind === 'heading' && block.id && block.text.trim().length > 0
          ? [
              {
                id: block.id,
                text: block.text.replace(/\s+/g, ' ').trim(),
                // The page is what makes an entry a distance, not just a phrase.
                page: page.index,
                // What the page said about the heading's own scale, 0 when it said nothing.
                size: block.size ?? 0,
              },
            ]
          : [],
      ),
    )
    const normalize = (value: string) =>
      value.replace(/\s+/g, ' ').trim().toLocaleLowerCase('ru-RU')
    return items.length > 0 && normalize(items[0]?.text ?? '') === normalize(title)
      ? items.slice(1)
      : items
  }, [canonical, title])

  /**
   * The one level an OCR outline can honestly show: the headings that are visibly bigger
   * than the rest of the list, measured from the entries themselves.
   */
  const outlineBreak = useMemo(() => sectionBreak(outline.map((item) => item.size)), [outline])

  // A wall of entries without a filter is not navigation, it is a scrollbar.
  const showOutlineFilter = outline.length > OUTLINE_FILTER_AFTER
  const outlineQuery = outlineFilter.trim().toLocaleLowerCase('ru-RU')
  const shownOutline = useMemo(
    () =>
      outlineQuery
        ? outline.filter((item) => item.text.toLocaleLowerCase('ru-RU').includes(outlineQuery))
        : outline,
    [outline, outlineQuery],
  )

  // A map longer than its window is a map with an edge the reader cannot see; the outline
  // says so the same way every other watch window here does.
  const outlineMore = useMoreBelow(outlineBoxRef, shownOutline.length)
  // The panel is not in the document until it opens, so its key carries the openness:
  // a hook that measured a missing element once would never look again.
  const outlinePanelMore = useMoreBelow(
    outlinePanelRef,
    `${shownOutline.length}:${outlineOpen ? 'open' : 'shut'}`,
  )
  // The rail follows the reading line in the single-column view; in the split the text pane
  // is its own scroller and the rail is hidden, so window scroll is the only source.
  useEffect(() => {
    if (comparing) return
    const root = listRef.current
    if (!root) return
    const ids = new Set(outline.map((item) => item.id))
    const list = root
    let frame = 0
    function update() {
      frame = 0
      const nodes = Array.from(list.querySelectorAll('[data-block-id]'))
      if (nodes.length === 0) return
      const line = Math.min(OUTLINE_LINE_MAX, Math.round(window.innerHeight * OUTLINE_LINE_RATIO))
      // Blocks are in document order, so the reading line is a binary search, not a walk
      // over 600 rectangles on every frame.
      let low = 0
      let high = nodes.length - 1
      let found = -1
      while (low <= high) {
        const middle = (low + high) >> 1
        const top = nodes[middle]?.getBoundingClientRect().top ?? 0
        if (top <= line) {
          found = middle
          low = middle + 1
        } else {
          high = middle - 1
        }
      }
      // The nearest heading above the line: a paragraph between two sections belongs to
      // the section it follows, not to nothing.
      let id: string | null = null
      for (let index = found; index >= 0; index -= 1) {
        const candidate = nodes[index]?.getAttribute('data-block-id') ?? null
        if (candidate && ids.has(candidate)) {
          id = candidate
          break
        }
      }
      setOutlineCurrent(id)
      // The page the reading line is on: the same measurement, read once more for the sheet
      // the reader has in front of them. A jump form that opens on page 1 while the reader
      // is on page 40 asks them to remember where they already are.
      const sheets = list.querySelectorAll<HTMLElement>('[data-page-index]')
      let page = Number(sheets[0]?.dataset.pageIndex ?? 0)
      for (const sheet of sheets) {
        if (sheet.getBoundingClientRect().top > line) break
        page = Number(sheet.dataset.pageIndex ?? page)
      }
      setCurrentPage(page)
    }
    function schedule() {
      if (frame) return
      frame = requestAnimationFrame(update)
    }
    update()
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    return () => {
      if (frame) cancelAnimationFrame(frame)
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
    }
  }, [comparing, outline])

  /**
   * The rail keeps the reader's heading in view, and moves nothing else.
   *
   * `scrollIntoView` would do this in one line and would also drag the window: an outline
   * that scrolls the page it describes is a map that turns the map. So the rail scrolls
   * itself, by the difference between the row and its own box.
   */
  useEffect(() => {
    const box = outlineBoxRef.current
    const row = outlineRowRef.current
    if (!box || !row) return
    const boxRect = box.getBoundingClientRect()
    const rowRect = row.getBoundingClientRect()
    const above = rowRect.top - boxRect.top
    if (above < 0) box.scrollTop += above
    else if (above + rowRect.height > box.clientHeight) {
      box.scrollTop += above + rowRect.height - box.clientHeight
    }
  }, [outlineCurrent])

  function jumpToBlock(id: string) {
    // The outline closes in the same click; scrolling after that commit lands on the heading
    // instead of where the open panel used to push it.
    requestAnimationFrame(() => {
      document.getElementById(`block-${id}`)?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    })
  }

  const mediaType = pages.data?.media_type ?? ''
  // A format that can hold a scan is not the same as a document that has one: a text
  // import of a PDF has pages and blocks and no raster. One cheap render settles it, and
  // the answer hides the switch rather than leaving a mode that only reports its absence.
  // Nothing is offered before that answer: while the probe is pending every page would ask
  // for its own raster, so a corpus without scans paid one 410 per page. One question per
  // document is the whole point.
  const rasterProbe = usePageRaster(documentId, canonical[0]?.page.index ?? -1)
  const canHoldScan = mediaType === 'application/pdf' || mediaType.startsWith('image/')
  const scanAvailable = canHoldScan && rasterProbe.isSuccess
  // A probe that failed for a reason other than "there is no raster" is not a verdict
  // about the document: the scan may be there and the server unable to render it right
  // now. Staying silent would leave the reader believing the page has no image at all.
  const rasterBroken = canHoldScan && rasterProbe.isError && !pageHasNoRaster(rasterProbe.error)
  const mode: ViewMode = scanAvailable ? viewMode : 'text'

  // The stored mode is a preference; a page that cannot be shown as a scan overrides it
  // at render time, so a bookmarked split on a text document opens as text and the
  // preference survives for the next document that does have scans.

  usePageTitle(title || 'Документ')

  useDismiss(pagesOpen, () => setPagesOpen(false), [pagesRef, pagesButtonRef])
  useDismiss(outlineOpen, () => setOutlineOpen(false), [outlinePanelRef, outlineButtonRef])

  useEffect(() => {
    if (!pagesOpen) return
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setPagesOpen(false)
      pagesButtonRef.current?.focus()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [pagesOpen])

  /**
   * A document opens from the corpus, from a search result, from the queue and from a
   * citation inside a dialogue, and each of those is a different place to return to. History
   * already holds that place — the corpus would lose the reader's page and filters, and would
   * pull them out of a chat. Opening a document in a fresh tab has nothing behind it, and
   * then the list is the only honest destination.
   */
  function leave() {
    if (router.history.canGoBack()) {
      router.history.back()
      return
    }
    void navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })
  }

  async function deleteDocument() {
    try {
      await remove.mutateAsync(documentId)
      await navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })
    } catch {
      // Rendered below; the reader stays so the failure is visible next to the document.
    }
  }

  async function saveTitle() {
    const next = draft.trim()
    if (!next || rename.isPending) return
    if (next === title) {
      setRenaming(false)
      return
    }
    try {
      await rename.mutateAsync({ documentId, title: next })
      setRenaming(false)
    } catch {
      // The old name stays on screen; the failure is shown under the header.
    }
  }

  // A document that is not there is a verdict, not a screen. It used to render the whole
  // apparatus around nothing: a title («Документ без названия») that named a document the
  // next paragraph said did not exist, a tools strip whose every button acted on a text
  // that was not in the DOM, and an empty state in a card. None of that is furniture the
  // reader can use, so none of it is drawn; the way out is the one thing offered.
  if (!windowed && pages.data && canonical.length === 0) {
    return (
      <div className="mx-auto w-full max-w-2xl">
        {/* The verdict is the screen, so it is also the page's heading: a screen with no
            `h1` is a screen a screen reader cannot name. */}
        <h1 className="sr-only">Документ не найден</h1>
        <EmptyState
          title="Документ не найден"
          action={
            <Button
              variant="secondary"
              onClick={() => void navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })}
            >
              К документам
            </Button>
          }
        >
          Ссылка могла устареть: такого документа больше нет.
        </EmptyState>
      </div>
    )
  }

  return (
    <div className="mx-auto w-full max-w-6xl space-y-4">
      {/*
        A 168-page document is 600 tab stops of page furniture; the first thing a keyboard
        meets should be the text, not the header, the outline and the page toolbars.
      */}
      <a
        href="#doc-start"
        className="sr-only focus:not-sr-only focus:absolute focus:left-0 focus:top-0 focus:z-30 focus:rounded-control focus:bg-ink focus:px-3 focus:py-2 focus:text-small focus:text-sheet"
      >
        К документу
      </a>
      {/*
        A document is tens of thousands of pixels tall, and its own tools — find, contents,
        pages, actions — used to leave with the title. They stand on their own sticky strip
        instead, outside the head: `sticky` is bounded by its parent, so tools nested in a
        fifty-pixel header can only ever be fifty pixels of help. While the find bar is open
        it is the one thing that sticks, so the two never stack into a second header.
      */}
      <div
        className={`flex flex-wrap items-center justify-between gap-2 ${
          searchOpen
            ? ''
            : 'sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper/95 px-1 py-2 backdrop-blur md:top-14'
        }`}
      >
        <button
          type="button"
          onClick={leave}
          className="inline-flex min-h-11 items-center gap-1 text-caption text-ink-soft transition-colors can-hover:text-ink md:min-h-6"
        >
          <span aria-hidden="true">←</span> Назад
        </button>
        {/* `relative` here, so the popovers below hang from this row and not from the masthead. */}
        <div className="relative flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            aria-expanded={searchOpen}
            aria-label="Найти в тексте документа"
            onClick={() => {
              setSearchOpen((open) => !open)
              if (searchOpen) setQuery('')
            }}
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              className="size-4"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="6.5" />
              <path d="m16 16 4.5 4.5" />
            </svg>
            <span className="hidden sm:inline">В тексте</span>
          </Button>
          {outline.length > 1 ? (
            <Button
              ref={outlineButtonRef}
              variant="ghost"
              size="sm"
              aria-expanded={outlineOpen}
              aria-label="Содержание"
              onClick={() => {
                setPagesOpen(false)
                setOutlineOpen((open) => !open)
              }}
              className={comparing ? '' : 'xl:hidden'}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                className="size-4"
                aria-hidden="true"
              >
                <path d="M4 6h16M4 12h16M4 18h10" />
              </svg>
              <span className="hidden sm:inline">Содержание</span>
            </Button>
          ) : null}
          {jumpable ? (
            <Button
              ref={pagesButtonRef}
              variant="ghost"
              size="sm"
              aria-expanded={pagesOpen}
              onClick={() => {
                setOutlineOpen(false)
                setPagesOpen((value) => !value)
              }}
            >
              Страницы
              <svg
                viewBox="0 0 12 8"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                className={`size-3 transition-transform duration-150 ease-out-quick ${
                  pagesOpen ? 'rotate-180' : ''
                }`}
              >
                <path d="M1 1.5 6 6.5l5-5" />
              </svg>
            </Button>
          ) : null}
          <ActionsMenu
            label="Действия с документом"
            items={[
              { label: 'Печать', onSelect: () => window.print() },
              ...(allowed
                ? [
                    {
                      label: 'Переименовать',
                      onSelect: () => {
                        setDraft(name)
                        setRenaming(true)
                      },
                    },
                    {
                      // The engine is not always the same engine: a page read badly by an
                      // old one is repaired by reading it again, and this is the whole
                      // document at once (ADR-0044). Rare, so it lives in the menu.
                      label: 'Распознать заново',
                      onSelect: () => setConfirmReread(true),
                    },
                    {
                      label: 'Удалить документ',
                      danger: true,
                      onSelect: () => setConfirmDelete(true),
                    },
                  ]
                : []),
            ]}
          />
          {pagesOpen && jumpable ? (
            <div
              ref={pagesRef}
              style={{
                right: pagesAnchor.offset,
                maxHeight: pagesAnchor.panel.size || undefined,
              }}
              /* As wide as the form inside it, not as wide as a panel may be: one line
                 («Страница · 1 · из 36») and one act need 200 px, and 320 left a third of
                 the surface empty on both sides of the only thing it holds. */
              className="absolute top-full z-20 mt-2 w-auto max-w-[calc(100vw-2rem)] overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-3 shadow-pop"
            >
              <PageJumpForm
                current={currentPage}
                pageCount={pageCount}
                onSubmit={(index) => {
                  setPagesOpen(false)
                  goToPage(index)
                }}
              />
            </div>
          ) : null}
          {outlineOpen && outline.length > 1 ? (
            <div
              ref={outlinePanelRef}
              style={{
                right: outlineAnchor.offset,
                width: outlineAnchor.width,
                maxHeight: outlineAnchor.panel.size || undefined,
              }}
              className={`absolute top-full z-20 mt-2 overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-2 shadow-pop ${
                comparing ? '' : 'xl:hidden'
              } ${outlinePanelMore ? 'scroll-shade' : ''}`}
            >
              {showOutlineFilter ? (
                <label className="mb-1 block px-1">
                  <span className="sr-only">Найти раздел</span>
                  <input
                    type="search"
                    value={outlineFilter}
                    onChange={(event) => setOutlineFilter(event.target.value)}
                    placeholder="Найти раздел"
                    className={OUTLINE_FIELD}
                  />
                </label>
              ) : null}
              {shownOutline.length === 0 ? (
                <p className={OUTLINE_EMPTY}>Ничего не нашлось.</p>
              ) : (
                <ul className="space-y-0.5">
                  {shownOutline.map((item) => (
                    <li key={item.id}>
                      {/* One list, one set of facts: the panel and the rail show the same
                          entry the same way, down to the page it lands on and the mark that
                          says the reader is already there. */}
                      <button
                        type="button"
                        onClick={() => {
                          setOutlineOpen(false)
                          jumpToBlock(item.id)
                        }}
                        aria-current={item.id === outlineCurrent ? 'true' : undefined}
                        className={`${OUTLINE_ROW} ${OUTLINE_ROW_PANEL} ${
                          item.id === outlineCurrent
                            ? 'bg-marker-soft/60 font-medium text-ink'
                            : OUTLINE_ROW_IDLE
                        } ${outlineBreak > 0 && item.size >= outlineBreak ? OUTLINE_GAP : ''}`}
                      >
                        <span className="line-clamp-2 min-w-0 flex-1">{item.text}</span>
                        <span className="numeric shrink-0 font-mono text-micro text-ink-faint">
                          {item.page + 1}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : null}
        </div>
      </div>

      <header className="relative space-y-3 border-b border-rule pb-4">
        <div className="min-w-0">
          <h1
            className={`break-words tracking-[-0.01em] text-ink ${
              fromFile ? 'font-mono text-read break-all' : 'font-serif text-heading sm:text-display'
            }`}
            title={source && source !== title ? source : undefined}
          >
            {title}
          </h1>
          {subtitle ? (
            <p className="numeric mt-1 truncate text-caption text-ink-faint" title={subtitle}>
              {subtitle}
            </p>
          ) : null}
        </div>

        {renaming ? (
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void saveTitle()
            }}
          >
            <label className="min-w-0 flex-1 basis-56">
              <span className="sr-only">Новое название документа</span>
              <input
                autoFocus
                value={draft}
                maxLength={300}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') setRenaming(false)
                }}
                className="field"
              />
            </label>
            <Button type="submit" size="sm" disabled={rename.isPending || !draft.trim()}>
              {rename.isPending ? 'Сохраняю…' : 'Сохранить'}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setRenaming(false)}
              disabled={rename.isPending}
            >
              Отмена
            </Button>
          </form>
        ) : null}

        {confirmReread ? (
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1" data-confirm-reread>
            {/* The count is the reason the answer is not simply «да»: the pages a person
                corrected are exactly the ones a re-read must not touch. When there are none,
                the screen has nothing to warn about and says only what it is about to do. */}
            <span className="max-w-measure text-small text-ink-soft">
              Прочитать заново все страницы?
              {correctedCount > 0 ? (
                <>
                  {' '}
                  Исправлено человеком: <span className="numeric">{correctedCount}</span> —
                  останется как есть.
                </>
              ) : null}
            </span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void readDocumentAgain()}
              disabled={rereadDocument.isPending}
            >
              {rereadDocument.isPending ? 'Ставлю в очередь…' : 'Распознать заново'}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setConfirmReread(false)}>
              Оставить
            </Button>
          </div>
        ) : null}

        {rereadQueued ? (
          <p className="text-caption text-ink-faint" data-reread-queued>
            {/* A job was queued, not finished: the line says what happened, so it stays true
                for as long as it is on screen. The word that names the place is the link —
                a second "очередь" at the end of the sentence would be the same fact twice. */}
            Документ в{' '}
            <Link to="/queue" className="underline decoration-rule-strong underline-offset-4">
              очереди
            </Link>{' '}
            на перечитывание.
          </p>
        ) : null}

        {confirmDelete ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-small text-ink-soft">Удалить «{title}»?</span>
            <Button
              variant="danger"
              size="sm"
              onClick={() => void deleteDocument()}
              disabled={remove.isPending}
            >
              {remove.isPending ? 'Удаляю…' : 'Удалить'}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>
              Отмена
            </Button>
          </div>
        ) : null}
      </header>

      {rename.isError ? <ErrorNotice error={rename.error} title="Название не сохранилось" /> : null}
      {remove.isError ? <ErrorNotice error={remove.error} title="Документ не удалился" /> : null}
      {rereadDocument.isError ? (
        <ErrorNotice error={rereadDocument.error} title="Документ не поставлен в очередь" />
      ) : null}

      {searchOpen ? (
        <div className="sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper/95 px-1 py-2 backdrop-blur md:top-14">
          <div className="flex flex-wrap items-center gap-2">
            <label className="min-w-0 flex-1">
              <span className="sr-only">Найти в тексте документа</span>
              <input
                autoFocus
                type="search"
                value={query}
                onChange={(event) => {
                  setHit(0)
                  setQuery(event.target.value)
                }}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') {
                    setSearchOpen(false)
                    setQuery('')
                  }
                }}
                placeholder="Найти в тексте"
                className="field"
              />
            </label>
            {query.trim().length >= 2 ? (
              <div className="flex items-center gap-1 text-caption text-ink-soft">
                <span className="px-1" aria-live="polite">
                  {hits === 0 ? 'не найдено' : `${hit + 1} из ${hits}`}
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => jump(hit - 1)}
                  disabled={hits === 0}
                >
                  ↑
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => jump(hit + 1)}
                  disabled={hits === 0}
                >
                  ↓
                </Button>
              </div>
            ) : null}
            <CloseButton
              label="Закрыть поиск"
              onClick={() => {
                setSearchOpen(false)
                setQuery('')
              }}
            />
          </div>
        </div>
      ) : null}

      {windowed && multiPage && canonical.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 text-caption text-ink-faint">
          <span>Показаны: {pagesLabel(search.page_from ?? 0, search.page_to ?? 0)}</span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => shift(-(span + 1))}
            disabled={(search.page_from ?? 0) === 0}
          >
            ← Раньше
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => shift(span + 1)}
            disabled={(search.page_to ?? 0) >= pageCount - 1}
          >
            Позже →
          </Button>
          <Button variant="ghost" size="sm" onClick={() => open({})}>
            Весь документ
          </Button>
        </div>
      ) : null}

      {scanAvailable && canonical.length > 0 ? (
        <div
          className={`${comparing ? 'w-full' : 'mx-auto w-full max-w-sheet'} flex items-start justify-between gap-2`}
        >
          <ViewSwitch mode={mode} onChange={setViewMode} />
          {mode === 'text' ? null : <ScanLampToggle />}
        </div>
      ) : null}

      {rasterBroken && canonical.length > 0 ? (
        <div
          className={`${comparing ? 'w-full' : 'mx-auto w-full max-w-sheet'} flex items-center justify-between gap-3`}
        >
          <p className="text-caption text-ink-soft">
            Скан не открылся: страницу не удалось отрисовать. Текст читается как обычно.
          </p>
          <Button variant="ghost" size="sm" onClick={() => void rasterProbe.refetch()}>
            Повторить
          </Button>
        </div>
      ) : null}

      {/* The whole document only: a window of it would understate the count it prints. */}
      {!windowed && pages.data && pages.data.pages.length > 0 ? (
        <div className="mx-auto w-full max-w-sheet">
          <ReviewPanel
            pages={corrections}
            corrected={review.data?.corrected ?? 0}
            onGoToPage={goToPage}
            onReindex={() => reindex.mutate()}
            reindexed={reindex.data?.chunks ?? null}
          />
        </div>
      ) : null}

      <div className="flex items-start gap-8">
        <div className="min-w-0 flex-1 space-y-4">
          {pages.isPending ? <Spinner label="Загружаю документ…" /> : null}

          {pages.isError ? (
            <div className="space-y-2">
              <ErrorNotice
                error={pages.error}
                title="Документ не загрузился"
                onRetry={() => void pages.refetch()}
              />
            </div>
          ) : null}

          {pages.data ? (
            canonical.length === 0 ? (
              /* Only a window can be here: a document that is not there left the screen
                 above. The verdict stands on the page, not in a card. */
              <EmptyState
                title="В этом диапазоне нет страниц"
                action={
                  <Button variant="secondary" size="sm" onClick={() => open({})}>
                    Показать весь документ
                  </Button>
                }
              >
                Возможно, страницы за пределами документа, или он был обновлён.
              </EmptyState>
            ) : comparing ? (
              <div
                ref={splitRef}
                aria-label="Сравнение текста и скана"
                style={paneRoom === null ? undefined : { marginBottom: paneCancel }}
                className="fixed inset-0 z-40 flex flex-col overscroll-none bg-paper lg:static lg:z-auto lg:grid lg:grid-cols-2 lg:gap-3 lg:bg-transparent"
              >
                <div className="flex shrink-0 items-center gap-2 border-b border-rule px-3 pb-2 pt-[calc(env(safe-area-inset-top)+0.5rem)] lg:hidden">
                  <p className="min-w-0 flex-1 truncate text-small font-medium text-ink">
                    {title}
                    <span className="text-ink-faint"> · сравнение</span>
                  </p>
                  <CloseButton label="Выйти из сравнения" onClick={() => setViewMode('text')} />
                </div>
                {/* `none`, not `contain`: iOS still rubber-bands the pane itself, and the
                    bounce opens a gap between the sheet and the pane edge. */}
                <div
                  ref={textPaneRef}
                  data-pane="text"
                  style={{ flexGrow: splitRatio, height: paneRoom ?? undefined }}
                  className={`min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-none p-3 lg:col-start-1 lg:h-[70dvh] lg:flex-none lg:p-0 ${textMore ? 'scroll-shade' : ''}`}
                >
                  {canonical.map(({ page, blocks: pageContent }) => (
                    <section
                      key={page.index}
                      id={`text-page-${page.index}`}
                      data-page-index={page.index}
                      className="group/page page-sheet page-sheet-tight scroll-mt-16"
                    >
                      {multiPage && editing !== page.index ? (
                        <PageMark
                          index={page.index}
                          action={pageEdit(page.index, pageContent.length === 0)}
                        />
                      ) : null}
                      <PageCorrection
                        page={page}
                        row={correctionsByPage.get(page.index)}
                        allowed={allowed}
                        editing={editing === page.index}
                        canEditWithoutRow={pageContent.length === 0}
                        line={multiPage}
                        saving={putLayout.isPending}
                        restoring={restoreLayout.isPending}
                        onEdit={() => openEditor(page.index)}
                        onSave={(body) => savePage(page.index, body)}
                        onCancel={closeEditor}
                        onReload={() => {
                          setEditing(null)
                          void review.refetch()
                        }}
                        onRestore={restorePage(page.index)}
                        onReread={readAgain(page.index)}
                        rereading={rereadPage.isPending}
                        seed={seed?.index === page.index ? seed.blocks : undefined}
                      >
                        {pageContent.length > 0 ? (
                          <DocumentView blocks={pageContent} query={query} mode="text" />
                        ) : (
                          <EmptyPageText scan={scanAvailable} />
                        )}
                      </PageCorrection>
                    </section>
                  ))}
                </div>
                <div
                  role="separator"
                  aria-orientation="horizontal"
                  aria-label="Изменить высоту панелей"
                  aria-valuemin={MIN_SPLIT * 100}
                  aria-valuemax={MAX_SPLIT * 100}
                  aria-valuenow={Math.round(splitRatio * 100)}
                  tabIndex={0}
                  onPointerDown={resizeStart}
                  onPointerMove={resizeMove}
                  onPointerUp={resizeEnd}
                  onPointerCancel={resizeEnd}
                  onKeyDown={resizeKey}
                  onDoubleClick={() => {
                    setSplitRatio(0.6)
                    requestAnimationFrame(syncNow)
                  }}
                  className="group flex h-5 shrink-0 cursor-row-resize touch-none items-center justify-center border-y border-rule bg-paper outline-none focus-visible:ring-2 focus-visible:ring-ink/40 lg:hidden"
                >
                  <span
                    aria-hidden="true"
                    className="h-0.5 w-9 rounded-full bg-rule-strong transition-colors duration-150 ease-out-quick group-hover:bg-ink-faint"
                  />
                </div>
                <div
                  ref={scanPaneRef}
                  data-pane="scan"
                  style={{ flexGrow: 1 - splitRatio, height: paneRoom ?? undefined }}
                  className={`min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-none p-3 pb-[calc(env(safe-area-inset-bottom)+0.75rem)] lg:col-start-2 lg:h-[70dvh] lg:flex-none lg:p-0 ${scanMore ? 'scroll-shade' : ''}`}
                >
                  {canonical.map(({ page, blocks: pageContent }) => (
                    <section
                      key={page.index}
                      id={`scan-page-${page.index}`}
                      data-page-index={page.index}
                      className="group/page page-sheet page-sheet-tight scroll-mt-16"
                    >
                      {multiPage && editing !== page.index ? (
                        <PageMark
                          index={page.index}
                          action={pageEdit(page.index, pageContent.length === 0)}
                        />
                      ) : null}
                      {/* The scan is not edited here, but the page it shows is: the note
                          steps aside while the text is open, and the editor carries the
                          reason instead of stacking a second row of capitals. */}
                      {editing === page.index ? null : (
                        <PageDoubt
                          reasons={correctionsByPage.get(page.index)?.reasons ?? []}
                          revision={correctionsByPage.get(page.index)?.revision ?? 0}
                        />
                      )}
                      <ScanPage
                        documentId={documentId}
                        page={page}
                        expandable
                        flat
                        activeBlockIds={activeBlockIds}
                        scrollToActive={false}
                        region={region?.index === page.index ? region.box : null}
                        onSelectRegion={
                          allowed && editing === null
                            ? (box) => readRegion(page.index, box)
                            : undefined
                        }
                      />
                      {/* The read belongs under the scan it came from: it is addressed to
                          this rectangle, and putting it in a dialog would hide the figure
                          a person is trying to read. */}
                      {region?.index === page.index ? (
                        <RegionRead
                          box={region.box}
                          busy={recognize.isPending}
                          error={recognize.error}
                          texts={
                            recognize.isPending
                              ? []
                              : (recognize.data?.blocks ?? []).map((block) => block.text)
                          }
                          onInsert={() => insertRegion(page.index)}
                          onDismiss={() => {
                            setRegion(null)
                            recognize.reset()
                          }}
                        />
                      ) : null}
                    </section>
                  ))}
                </div>
              </div>
            ) : (
              <ol ref={listRef} id="doc-start" tabIndex={-1} className="w-full space-y-5">
                {canonical.map(({ page, blocks: pageContent }) => (
                  <li
                    key={page.index}
                    id={`page-${page.index}`}
                    data-page-index={page.index}
                    /* A page range is not a reading surface for a side rail: nothing to
                       tab into, but a skip link can land here. */
                    tabIndex={-1}
                    className="group/page page-sheet scroll-mt-16 md:scroll-mt-28"
                  >
                    {multiPage && editing !== page.index ? (
                      <PageMark
                        index={page.index}
                        action={pageEdit(page.index, pageContent.length === 0)}
                      />
                    ) : null}
                    {/* The page's own line steps aside while the editor is open: the editor's
                        head takes its place, and two rows of capitals for one page would say
                        «СТР. 12» above «Стр. 12 · Правка». */}
                    <PageCorrection
                      page={page}
                      row={correctionsByPage.get(page.index)}
                      allowed={allowed}
                      editing={editing === page.index}
                      canEditWithoutRow={pageContent.length === 0}
                      line={multiPage}
                      saving={putLayout.isPending}
                      restoring={restoreLayout.isPending}
                      onEdit={() => openEditor(page.index)}
                      onSave={(body) => savePage(page.index, body)}
                      onCancel={closeEditor}
                      onReload={() => {
                        setEditing(null)
                        void review.refetch()
                      }}
                      onRestore={restorePage(page.index)}
                      onReread={readAgain(page.index)}
                      rereading={rereadPage.isPending}
                      seed={seed?.index === page.index ? seed.blocks : undefined}
                    >
                      {pageContent.length > 0 ? (
                        <DocumentView
                          blocks={pageContent}
                          query={query}
                          mode={mode}
                          onModeChange={setViewMode}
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
                  </li>
                ))}
              </ol>
            )
          ) : null}
        </div>

        {outline.length > 1 && !comparing ? (
          <nav
            aria-label="Содержание"
            /* The rail stands under the tools' strip, not under the masthead: a column
               whose first line is half-hidden behind a sticky band is a column with no
               heading. */
            className="sticky top-[6.75rem] hidden w-56 shrink-0 self-start xl:block"
          >
            <p className="rule-label mb-2">Содержание</p>
            {showOutlineFilter ? (
              <label className="mb-2 block">
                <span className="sr-only">Найти раздел</span>
                <input
                  type="search"
                  value={outlineFilter}
                  onChange={(event) => setOutlineFilter(event.target.value)}
                  placeholder="Найти раздел"
                  className={OUTLINE_FIELD}
                />
              </label>
            ) : null}
            {/*
              The rail scrolls on its own. A sticky column taller than the window cannot
              be read past its own height, and a 366-entry outline is 19 000px.
            */}
            <ul
              ref={outlineBoxRef}
              className={`max-h-[calc(100dvh-13rem)] space-y-0.5 overflow-y-auto border-l border-rule ${
                outlineMore ? 'scroll-shade' : ''
              }`}
              onKeyDown={(event) => {
                const last = shownOutline.length - 1
                if (last < 0) return
                const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0
                if (step === 0 && event.key !== 'Home' && event.key !== 'End') return
                event.preventDefault()
                const next =
                  event.key === 'Home'
                    ? 0
                    : event.key === 'End'
                      ? last
                      : Math.min(last, Math.max(0, outlineActive + step))
                setOutlineActive(next)
                const node = outlineRefs.current[next]
                node?.focus()
                node?.scrollIntoView({ block: 'nearest' })
              }}
            >
              {shownOutline.map((item, index) => (
                <li key={item.id}>
                  <button
                    type="button"
                    ref={(node) => {
                      outlineRefs.current[index] = node
                      if (node && item.id === outlineCurrent) outlineRowRef.current = node
                    }}
                    tabIndex={index === Math.min(outlineActive, shownOutline.length - 1) ? 0 : -1}
                    onClick={() => jumpToBlock(item.id)}
                    aria-current={item.id === outlineCurrent ? 'true' : undefined}
                    className={`${OUTLINE_ROW} ${OUTLINE_ROW_RAIL} border-transparent ${
                      item.id === outlineCurrent
                        ? 'border-ink font-medium text-ink'
                        : OUTLINE_ROW_IDLE
                    } ${outlineBreak > 0 && item.size >= outlineBreak ? OUTLINE_GAP : ''}`}
                  >
                    <span className="line-clamp-2 min-w-0 flex-1">{item.text}</span>
                    <span className="numeric shrink-0 font-mono text-micro text-ink-faint">
                      {item.page + 1}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {shownOutline.length === 0 ? <p className={OUTLINE_EMPTY}>Ничего не нашлось.</p> : null}
          </nav>
        ) : null}
      </div>
    </div>
  )
}
