import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from 'react'

import type { ViewMode } from '@/components/DocumentView'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import {
  alignPanes,
  clamp,
  READING_LINE,
  visibleBlockId,
  type PaneName,
  type ScrollGuard,
} from '@/lib/panes'
import { PANES_MEDIA, paneHeight, panePull } from '@/lib/split'

const SPLIT_RATIO_KEY = 'ocrrag.split.ratio'
const MIN_SPLIT = 0.3
const MAX_SPLIT = 0.7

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

/**
 * The text/scan comparison: the mode, the two panes, and the drag that divides them.
 *
 * One view mode belongs to the whole document, not to a page: switching it once should show
 * every page the same way, not leave the reader flipping a switch on each sheet. The mode is
 * tagged with the document it belongs to, so another document starts from text without an
 * effect that resets state after the first paint.
 */
export function useDocumentPanes(documentId: string, contentKey: unknown) {
  const [view, setView] = useState<{ id: string; mode: ViewMode }>({ id: documentId, mode: 'text' })
  const viewMode = view.id === documentId ? view.mode : 'text'
  // A split needs the whole width it can get: two narrow columns read worse than one mode
  // at a time, and the outline would take another 14rem from both.
  const comparing = viewMode === 'split'

  const listRef = useRef<HTMLOListElement | null>(null)
  const textPaneRef = useRef<HTMLDivElement | null>(null)
  const scanPaneRef = useRef<HTMLDivElement | null>(null)
  const guardRef = useRef<ScrollGuard['current']>({ pane: null, top: 0 })
  // The comparison fills what is left of the window under the head. Measured, because the
  // head is as tall as the document's name and its tools, and because a fraction of the
  // viewport made the page itself scroll by whatever the fraction missed.
  const splitRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<{ startY: number; startRatio: number; height: number } | null>(null)
  const [paneRoom, setPaneRoom] = useState<number | null>(null)
  const [paneCancel, setPanePull] = useState(0)
  const [splitRatio, setSplitRatio] = useState(readSplitRatio)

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

  useEffect(() => {
    writeSplitRatio(splitRatio)
  }, [splitRatio])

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
    setSplitRatio,
    textMore,
    scanMore,
    activeBlockIds,
    resizeStart,
    resizeMove,
    resizeEnd,
    resizeKey,
    syncNow,
    MIN_SPLIT,
    MAX_SPLIT,
  }
}
