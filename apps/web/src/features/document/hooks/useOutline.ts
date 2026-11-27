import { useEffect, useMemo, useRef, useState } from 'react'
import type { RefObject } from 'react'

import type { OutlineEntry, Page } from '@/api/types'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import type { Block } from '@/lib/document'
import { sectionBreak } from '@/lib/document'
import { scrollBehavior } from '@/lib/scroll'

/** Below this a list of headings fits under the eye; above it, it needs its own filter. */
const OUTLINE_FILTER_AFTER = 25
/**
 * Where the rail's "you are here" sits: a third of the window down, not just under the
 * header. At the header line a section whose heading is already in front of the reader
 * still belongs to the previous one, and the rail lags a page behind the text.
 */
const OUTLINE_LINE_RATIO = 0.4
const OUTLINE_LINE_MAX = 380

export type OutlineItem = {
  id: string
  text: string
  /** The page the heading is on: what makes an entry a distance, not just a phrase. */
  page: number
  /** What the page said about the heading's own scale, 0 when it said nothing. */
  size: number
  /** Server-supplied outline hierarchy (`1` for section breaks, `2` for ordinary headings). */
  level?: 1 | 2
}

type CanonicalPage = { page: Page; blocks: Block[] }

/**
 * The headings the OCR kept: a way into a long document that is not a page number.
 * Uses server-built `serverOutline` when provided, falling back to `canonical` blocks
 * for windowed views or fixtures without `outline`.
 */
export function useOutlineItems(
  canonical: CanonicalPage[],
  title: string,
  serverOutline: readonly OutlineEntry[] = [],
) {
  const outline = useMemo<OutlineItem[]>(() => {
    if (serverOutline.length > 0) {
      return serverOutline.map((entry) => ({
        id: entry.block_id,
        text: entry.text,
        page: entry.page,
        size: 0,
        level: entry.level,
      }))
    }
    const items = canonical.flatMap(({ page, blocks: pageContent }) =>
      pageContent.flatMap((block) =>
        block.kind === 'heading' && block.id && block.text.trim().length > 0
          ? [
              {
                id: block.id,
                text: block.text.replace(/\s+/g, ' ').trim(),
                page: page.index,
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
  }, [canonical, title, serverOutline])

  /**
   * The one level an OCR outline can honestly show: the headings that are visibly bigger
   * than the rest of the list, measured from the entries themselves.
   */
  const outlineBreak = useMemo(() => sectionBreak(outline.map((item) => item.size)), [outline])

  // A wall of entries without a filter is not navigation, it is a scrollbar.
  const [outlineFilter, setOutlineFilter] = useState('')
  const showOutlineFilter = outline.length > OUTLINE_FILTER_AFTER
  const outlineQuery = outlineFilter.trim().toLocaleLowerCase('ru-RU')
  const shownOutline = useMemo(
    () =>
      outlineQuery
        ? outline.filter((item) => item.text.toLocaleLowerCase('ru-RU').includes(outlineQuery))
        : outline,
    [outline, outlineQuery],
  )
  return { outline, outlineBreak, showOutlineFilter, outlineFilter, setOutlineFilter, shownOutline }
}

/**
 * The rail's reading line: which heading the reader is under, and which page is in front of
 * them. Both are one measurement of the same list, taken once per frame.
 */
export function useOutlineReadingLine({
  outline,
  shownOutline,
  comparing,
  outlineOpen,
  listRef,
  outlinePanelRef,
}: {
  outline: OutlineItem[]
  shownOutline: OutlineItem[]
  comparing: boolean
  outlineOpen: boolean
  listRef: RefObject<HTMLElement | null>
  outlinePanelRef: RefObject<HTMLDivElement | null>
}) {
  const [outlineActive, setOutlineActive] = useState(0)
  const [outlineCurrent, setOutlineCurrent] = useState<string | null>(null)
  /** The page under the reading line, for the jump form's own starting point. */
  const [currentPage, setCurrentPage] = useState(0)
  const outlineBoxRef = useRef<HTMLUListElement>(null)
  const outlineRowRef = useRef<HTMLButtonElement | null>(null)
  const outlineRefs = useRef<(HTMLButtonElement | null)[]>([])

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
  }, [comparing, outline, listRef])

  /**
   * The rail keeps the reader's heading in view, and moves nothing else.
   *
   * `scrollIntoView` would do this in one line and would also drag the window: an outline
   * that scrolls the page it describes is a map that turns the map. So the rail scrolls
   * itself, by the difference between the row and its own box.
   */
  //
  // It follows only a reader who was following it. A reader who scrolled the rail away from
  // the heading it showed is browsing the map; snapping the rail back on the next wheel tick
  // over the text threw them to the top of a 30-entry list.
  const followedRowRef = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    const box = outlineBoxRef.current
    const row = outlineRowRef.current
    if (!box || !row) return
    const boxRect = box.getBoundingClientRect()
    const inView = (node: HTMLElement) => {
      const rect = node.getBoundingClientRect()
      return rect.bottom > boxRect.top && rect.top < boxRect.top + box.clientHeight
    }
    if (inView(row)) {
      followedRowRef.current = row
      return
    }
    const followed = followedRowRef.current
    if (followed && followed !== row && followed.isConnected && box.contains(followed)) {
      if (!inView(followed)) return
    }
    const rowRect = row.getBoundingClientRect()
    const above = rowRect.top - boxRect.top
    if (above < 0) box.scrollTop += above
    else if (above + rowRect.height > box.clientHeight) {
      box.scrollTop += above + rowRect.height - box.clientHeight
    }
    followedRowRef.current = row
  }, [outlineCurrent])

  function jumpToBlock(id: string) {
    // The outline closes in the same click; scrolling after that commit lands on the heading
    // instead of where the open panel used to push it.
    requestAnimationFrame(() => {
      const target =
        document.getElementById(`block-${id}`) ??
        document.querySelector(`[data-block-id="${CSS.escape(id)}"]`)
      if (target) {
        target.scrollIntoView({ block: 'start', behavior: scrollBehavior() })
      } else {
        const item = outline.find((entry) => entry.id === id)
        if (item) {
          const pageTarget =
            document.getElementById(`page-${item.page}`) ??
            document.getElementById(`scan-page-${item.page}`) ??
            document.getElementById(`text-page-${item.page}`)
          pageTarget?.scrollIntoView({ block: 'start', behavior: scrollBehavior() })
        }
      }
    })
  }

  return {
    jumpToBlock,
    outlineActive,
    setOutlineActive,
    outlineCurrent,
    currentPage,
    outlineBoxRef,
    outlineRowRef,
    outlineRefs,
    outlineMore,
    outlinePanelMore,
  }
}
