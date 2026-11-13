import type { useNavigate } from '@tanstack/react-router'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from 'react'

import type { ViewMode } from '@/components/DocumentView'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import {
  currentNavigationType,
  PLACE_EVERY_MS,
  returnsToPlace,
  KEEP_PLACE,
  rememberDocumentPlace,
  takeDocumentPlace,
} from '@/lib/nav'
import {
  alignPanes,
  clamp,
  READING_LINE,
  visibleBlockId,
  type PaneName,
  type ScrollGuard,
} from '@/lib/panes'
import type { DocumentSearch } from '@/lib/search'
import { PANES_MEDIA, paneHeight, panePull } from '@/lib/split'

const SPLIT_RATIO_KEY = 'ocrrag.split.ratio'
const MIN_SPLIT = 0.3
const MAX_SPLIT = 0.7

// Two ratios, because they answer two questions: how much of a phone's height the text gets
// when the panes are stacked, and how much of a wide screen's width it gets when they stand
// side by side. A reader who gave the scan most of a monitor did not ask for a sliver of
// text on the phone.
const COLUMN_RATIO_KEY = 'ocrrag.split.columns'
const DEFAULT_SPLIT = 0.6
const DEFAULT_COLUMNS = 0.5

function readRatio(key: string, fallback: number): number {
  try {
    const stored = window.localStorage.getItem(key)
    const value = stored === null ? Number.NaN : Number(stored)
    if (Number.isFinite(value) && value >= MIN_SPLIT && value <= MAX_SPLIT) return value
  } catch {
    // Private mode or blocked storage: the default ratio still works for this tab.
  }
  return fallback
}

function writeRatio(key: string, value: number): void {
  try {
    window.localStorage.setItem(key, String(value))
  } catch {
    // The ratio is a preference, not state the document depends on.
  }
}

/** 50/50 is the one ratio worth snapping to; every other size is a deliberate drag. */
function snapToHalf(value: number): number {
  return Math.abs(value - 0.5) < 0.035 ? 0.5 : value
}

type Axis = 'rows' | 'columns'

/**
 * The text/scan comparison: the mode, the two panes, and the drag that divides them.
 *
 * One view mode belongs to the whole document, not to a page: switching it once should show
 * every page the same way, not leave the reader flipping a switch on each sheet. The mode
 * lives in the link (`?view=scan|split`), so reloading keeps the reader on the scan they
 * opened while a plain link to another document still starts from text.
 */
export function useDocumentPanes(
  documentId: string,
  contentKey: unknown,
  scanAvailable: boolean,
  view: DocumentSearch['view'],
  navigate: ReturnType<typeof useNavigate>,
) {
  const viewMode: ViewMode = scanAvailable ? (view ?? 'text') : 'text'
  // A split needs the whole width it can get: two narrow columns read worse than one mode
  // at a time, and the outline would take another 14rem from both.
  const comparing = viewMode === 'split'
  const pendingAlignRef = useRef<{ documentId: string; mode: ViewMode; id: string } | null>(null)
  const decidedDocRef = useRef<string | null>(null)
  const restoredPlaceRef = useRef<{ y: number; paneY?: number } | null>(null)
  const hasContent = Array.isArray(contentKey) ? contentKey.length > 0 : Boolean(contentKey)

  const listRef = useRef<HTMLOListElement | null>(null)
  const textPaneRef = useRef<HTMLDivElement | null>(null)
  const scanPaneRef = useRef<HTMLDivElement | null>(null)
  const guardRef = useRef<ScrollGuard['current']>({ pane: null, top: 0 })
  // The comparison fills what is left of the window under the head. Measured, because the
  // head is as tall as the document's name and its tools, and because a fraction of the
  // viewport made the page itself scroll by whatever the fraction missed.
  const splitRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{ axis: Axis; start: number; startRatio: number; size: number } | null>(
    null,
  )
  const [paneRoom, setPaneRoom] = useState<number | null>(null)
  const [paneCancel, setPanePull] = useState(0)
  const [splitRatio, setSplitRatio] = useState(() => readRatio(SPLIT_RATIO_KEY, DEFAULT_SPLIT))
  const [columnRatio, setColumnRatio] = useState(() => readRatio(COLUMN_RATIO_KEY, DEFAULT_COLUMNS))

  useLayoutEffect(() => {
    if (!comparing) return
    const query = typeof window.matchMedia === 'function' ? window.matchMedia(PANES_MEDIA) : null
    const measure = () => {
      // A phone stacks the panes and gives them the whole screen; only the grid measures.
      if (!query?.matches) {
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
    query?.addEventListener('change', measure)
    return () => {
      window.removeEventListener('resize', measure)
      query?.removeEventListener('change', measure)
    }
  }, [comparing])

  // Two ratios, one write: a preference is remembered the moment it is dragged, and writing
  // both is cheaper than knowing which one moved.
  useEffect(() => {
    writeRatio(SPLIT_RATIO_KEY, splitRatio)
    writeRatio(COLUMN_RATIO_KEY, columnRatio)
  }, [splitRatio, columnRatio])

  useLayoutEffect(() => {
    if (decidedDocRef.current !== documentId) {
      decidedDocRef.current = documentId
      // A reload and the Back that returns to this document are both "the same reading".
      restoredPlaceRef.current = returnsToPlace(currentNavigationType())
        ? takeDocumentPlace(window.sessionStorage, documentId)
        : null
    }
    const place = restoredPlaceRef.current
    if (!place || !hasContent) return
    if (view === 'split') {
      if (!comparing) return
      const pane = textPaneRef.current
      if (!pane) return
      restoredPlaceRef.current = null
      if (place.paneY !== undefined) {
        pane.scrollTop = place.paneY
      }
      return
    }
    if (view === 'scan' && !scanAvailable) return
    restoredPlaceRef.current = null
    if (place.y > 0) {
      window.scrollTo(0, place.y)
    }
  }, [documentId, hasContent, view, comparing, scanAvailable, paneRoom])

  // The place is written while it is being read, not when the screen goes away: by then the
  // router has already reset the window to the top of the next screen, and a place written
  // there is 0. One write per few hundred milliseconds of scrolling, plus the two exits that
  // scroll nothing — closing the tab and reloading it.
  useEffect(() => {
    let written = 0
    function keep() {
      const now = performance.now()
      if (now - written < PLACE_EVERY_MS) return
      written = now
      // The top of the document is no place — and the router resets the window there as it
      // leaves, which is a scroll event like any other.
      const y = Math.round(window.scrollY)
      const paneY = comparing ? Math.round(textPaneRef.current?.scrollTop ?? 0) : undefined
      if (y <= 0 && !paneY) return
      rememberDocumentPlace(window.sessionStorage, { documentId, y, paneY })
    }
    window.addEventListener('scroll', keep, { passive: true })
    window.addEventListener('pagehide', keep)
    return () => {
      window.removeEventListener('scroll', keep)
      window.removeEventListener('pagehide', keep)
    }
  }, [documentId, comparing])

  // A pane is a scroll window, and a scroll window says it was cut — otherwise the last
  // line of the page runs into the bottom edge of the screen and reads as a clipped
  // picture rather than as a document with more under it. Two panes, two cuts, one manner.
  const textMore = useMoreBelow(textPaneRef, comparing ? 'split' : null)
  const scanMore = useMoreBelow(scanPaneRef, comparing ? 'split' : null)

  const [activeBlock, setActiveBlock] = useState<string | null>(null)
  const activeBlockRef = useRef<string | null>(null)
  const markActive = useCallback((id: string | null) => {
    if (activeBlockRef.current === id) return
    activeBlockRef.current = id
    setActiveBlock(id)
  }, [])
  const activeBlockIds = useMemo(() => (activeBlock ? [activeBlock] : []), [activeBlock])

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
  }, [comparing, markActive, contentKey])

  function syncNow() {
    const text = textPaneRef.current
    const scan = scanPaneRef.current
    if (!text || !scan) return
    markActive(alignPanes(text, scan, 'back', 'scan', guardRef))
  }

  useEffect(() => {
    const pending = pendingAlignRef.current
    if (!pending) return
    if (pending.documentId !== documentId) {
      pendingAlignRef.current = null
      return
    }
    if (pending.mode !== viewMode) return
    pendingAlignRef.current = null
    const frame = requestAnimationFrame(() => {
      const next = textPaneRef.current
      if (viewMode === 'split' && next) {
        const block = next.querySelector(`[data-block-id="${CSS.escape(pending.id)}"]`)
        if (block) {
          next.scrollTop +=
            block.getBoundingClientRect().top - next.getBoundingClientRect().top - READING_LINE
          return
        }
      }
      document.getElementById(`block-${pending.id}`)?.scrollIntoView({ block: 'start' })
    })
    return () => cancelAnimationFrame(frame)
  }, [documentId, viewMode])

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
    pendingAlignRef.current = id ? { documentId, mode, id } : null
    void navigate({
      to: '/corpus/$documentId',
      params: { documentId },
      search: (prev) => ({
        ...prev,
        view: mode === 'text' ? undefined : mode,
      }),
      ...KEEP_PLACE,
    })
  }

  // One divider, two axes: stacked panes share a height and are dragged up and down, panes
  // side by side share a width and are dragged left and right. Everything else — the
  // limits, the snap to the middle, the keys — is the same gesture.
  type Pointer = ReactPointerEvent<HTMLDivElement>
  const setRatio = (axis: Axis) => (axis === 'rows' ? setSplitRatio : setColumnRatio)
  const point = (axis: Axis, event: Pointer) => (axis === 'rows' ? event.clientY : event.clientX)

  function resizeStart(axis: Axis, event: Pointer) {
    if (event.pointerType === 'mouse' && event.button !== 0) return
    const text = textPaneRef.current
    const scan = scanPaneRef.current
    const size =
      axis === 'rows'
        ? (text?.clientHeight ?? 0) + (scan?.clientHeight ?? 0)
        : (text?.clientWidth ?? 0) + (scan?.clientWidth ?? 0)
    if (size <= 0) return
    const startRatio = axis === 'rows' ? splitRatio : columnRatio
    dragRef.current = { axis, start: point(axis, event), startRatio, size }
    event.currentTarget.setPointerCapture(event.pointerId)
    event.preventDefault()
  }

  function resizeMove(axis: Axis, event: Pointer) {
    const drag = dragRef.current
    if (!drag || drag.axis !== axis) return
    setRatio(axis)(
      clamp(drag.startRatio + (point(axis, event) - drag.start) / drag.size, MIN_SPLIT, MAX_SPLIT),
    )
  }

  function resizeEnd(axis: Axis, event: Pointer) {
    if (dragRef.current?.axis !== axis) return
    dragRef.current = null
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId)
    }
    setRatio(axis)(snapToHalf)
    requestAnimationFrame(syncNow)
  }

  function resizeKey(axis: Axis, event: ReactKeyboardEvent<HTMLDivElement>) {
    // The stacked divider keeps the keys it had (ArrowUp gives the text more); the upright
    // one follows the arrow, as the pointer would.
    const [less, more] = axis === 'rows' ? ['ArrowDown', 'ArrowUp'] : ['ArrowLeft', 'ArrowRight']
    if (event.key !== less && event.key !== more) return
    event.preventDefault()
    const step = event.shiftKey ? 0.1 : 0.05
    const by = event.key === more ? step : -step
    setRatio(axis)((value) => clamp(value + by, MIN_SPLIT, MAX_SPLIT))
    requestAnimationFrame(syncNow)
  }

  function resizeReset(axis: Axis) {
    setRatio(axis)(axis === 'rows' ? DEFAULT_SPLIT : DEFAULT_COLUMNS)
    requestAnimationFrame(syncNow)
  }

  const rowDivider = {
    start: (event: Pointer) => resizeStart('rows', event),
    move: (event: Pointer) => resizeMove('rows', event),
    end: (event: Pointer) => resizeEnd('rows', event),
    key: (event: ReactKeyboardEvent<HTMLDivElement>) => resizeKey('rows', event),
    reset: () => resizeReset('rows'),
  }
  const columnDivider = {
    start: (event: Pointer) => resizeStart('columns', event),
    move: (event: Pointer) => resizeMove('columns', event),
    end: (event: Pointer) => resizeEnd('columns', event),
    key: (event: ReactKeyboardEvent<HTMLDivElement>) => resizeKey('columns', event),
    reset: () => resizeReset('columns'),
  }

  return {
    viewMode,
    setViewMode,
    comparing,
    listRef,
    textPaneRef,
    scanPaneRef,
    splitRef,
    paneRoom,
    paneCancel,
    splitRatio,
    columnRatio,
    rowDivider,
    columnDivider,
    textMore,
    scanMore,
    activeBlockIds,
    syncNow,
    MIN_SPLIT,
    MAX_SPLIT,
  }
}
