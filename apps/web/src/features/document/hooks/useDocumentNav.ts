import type { useNavigate } from '@tanstack/react-router'
import { useCallback, useEffect, useRef } from 'react'

import type { DocumentSearch } from '@/lib/search'
import { CORPUS_PAGE_SIZE } from '@/lib/search'
import { isTypingTarget } from '@/lib/keys'
import { currentNavigationType, KEEP_PLACE, returnsToPlace } from '@/lib/nav'
import { scrollBehavior } from '@/lib/scroll'

/**
 * The cards the document is drawn on, one per page, whichever copy comes first.
 *
 * A split draws every page twice, and moving to a page moves both copies; counting the
 * copies would make the arrows in the text pane jump by two pages.
 */
function pageCards(): HTMLElement[] {
  const seen = new Set<string>()
  return Array.from(document.querySelectorAll<HTMLElement>('[data-page-index]')).filter((card) => {
    const index = card.dataset.pageIndex ?? ''
    if (seen.has(index)) return false
    seen.add(index)
    return true
  })
}

/**
 * Whether the keys belong to the reading surface. A single-letter shortcut that fires
 * everywhere is a shortcut the reader cannot escape (WCAG 2.1.4); the reader is in the text
 * when the focus is on a page, on the skip-link target, or nowhere in particular. Focus on
 * the toolbar, a form or a panel means the letters are doing something else.
 */
function inReadingArea(target: EventTarget | null): boolean {
  if (target === document.body || target === document.documentElement) return true
  return target instanceof Element && target.closest('#doc-start, [data-pane]') !== null
}

/**
 * Put the first cited block of a page under the sticky toolbar, so the citation's passage is
 * where the reader's eye lands. A page is often taller than the screen and a fragment sits
 * in its middle; page-level scrolling was the best a link could do before the citation
 * carried `block_ids`.
 *
 * The blocks are page elements with `id="block-<id>"`, and a page whose text has not been
 * drawn yet has none — the page itself is then the destination it always was.
 */
function scrollToBlock(blockIds: readonly string[]): boolean {
  for (const blockId of blockIds) {
    const element = document.getElementById(`block-${blockId}`)
    if (!element) continue
    element.scrollIntoView({ block: 'start', behavior: 'auto' })
    return true
  }
  return false
}

/** Put every copy of a page under the sticky toolbar. */
function scrollToPage(index: number, behavior: ScrollBehavior = scrollBehavior()) {
  document
    .querySelectorAll<HTMLElement>(`[data-page-index="${index}"]`)
    .forEach((card) => card.scrollIntoView({ block: 'start', behavior }))
}

/**
 * Moving through a document, by page and by window.
 *
 * A page is a place *inside* the document, not a place of its own: every move replaces the
 * history entry, so leaving the document returns to whatever opened it instead of walking
 * back through every page the reader visited (`KEEP_PLACE`). When the whole document is on
 * screen a page is a scroll; when only a window of it is (a citation link, or a document too
 * big to load) the window is what moves.
 */
export function useDocumentNav({
  documentId,
  navigate,
  pageFrom,
  pageTo,
  pageCount,
  windowed,
  pagesError,
  pagesData,
  blocks,
  canGoBack,
  onBack,
}: {
  documentId: string
  navigate: ReturnType<typeof useNavigate>
  canGoBack: () => boolean
  onBack: () => void
  pageFrom: number | undefined
  pageTo: number | undefined
  pageCount: number
  windowed: boolean
  pagesError: boolean
  pagesData: unknown
  /** The blocks the citation named, when the reader arrived from one. */
  blocks?: readonly string[]
}) {
  const span = windowed ? (pageTo ?? 0) - (pageFrom ?? 0) : 0

  const open = useCallback(
    (next: DocumentSearch) => {
      void navigate({
        to: '/corpus/$documentId',
        params: { documentId },
        search: (prev) => ({
          ...(prev.view ? { view: prev.view } : {}),
          ...next,
        }),
        ...KEEP_PLACE,
      })
    },
    [documentId, navigate],
  )

  const shift = useCallback(
    (delta: number) => {
      if (!windowed) return
      const last = Math.max(0, pageCount - 1)
      const start = Math.min(Math.max(0, (pageFrom ?? 0) + delta), last)
      open({ page_from: start, page_to: Math.min(start + span, last) })
    },
    [open, pageCount, pageFrom, span, windowed],
  )

  const goToPage = useCallback(
    (index: number) => {
      const last = Math.max(0, pageCount - 1)
      const target = Math.min(Math.max(0, index), last)
      if (!windowed && !pagesError) {
        scrollToPage(target)
        return
      }
      open({ page_from: target, page_to: Math.min(target + span, last) })
    },
    [open, pageCount, pagesError, span, windowed],
  )

  /**
   * A document opens from the corpus, from a search result, from the queue and from a
   * citation inside a dialogue, and each of those is a different place to return to.
   * History already holds that place — the corpus would lose the reader's page and filters,
   * and would pull them out of a chat. Opening a document in a fresh tab has nothing behind
   * it, and then the list is the only honest destination.
   */
  const leave = useCallback(() => {
    if (canGoBack()) {
      onBack()
      return
    }
    void navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })
  }, [canGoBack, navigate, onBack])

  // The citation's own blocks, scrolled to once when the page they belong to is drawn. The
  // page comes first: it is what the route loads, and a block inside an undrawn page is a
  // question about the future. The list is also in the effect's dependencies, so a new
  // address scrolls again even when its page window stayed the same.
  const blockLanded = useRef('')

  const initialWindow = useRef(`${pageFrom ?? ''}:${pageTo ?? ''}`)
  // A citation link points at a page window, which may start far down the document. One
  // frame after the commit the router has stopped scrolling and the first page can be put
  // under the sticky toolbar — unless this is the reader coming back to a document they
  // were already reading, where the remembered place is the one to keep.
  useEffect(() => {
    if (pageFrom === undefined) return
    const key = `${pageFrom}:${pageTo ?? ''}`
    const sameInitialWindow = key === initialWindow.current
    initialWindow.current = key
    if (sameInitialWindow && returnsToPlace(currentNavigationType()) && window.scrollY > 0) return
    const frame = requestAnimationFrame(() => {
      const landing = blocks
      const key = landing?.length ? `${pageFrom}:${landing.join(',')}` : ''
      if (key && key !== blockLanded.current && scrollToBlock(landing ?? [])) {
        blockLanded.current = key
        return
      }
      scrollToPage(pageFrom, 'auto')
    })
    return () => cancelAnimationFrame(frame)
  }, [blocks, pageFrom, pageTo, pagesData])

  // J/K and the arrows move one page at a time. A window is only what is loaded, so the
  // window moves; the whole document is already on screen, so scrolling is enough.
  // J/K are read by `event.code`, so the physical key works in a Russian layout too; they
  // answer only in the reading area, while the arrows stay available to the whole screen.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey) return
      if (isTypingTarget(event.target)) return
      const letter = event.code === 'KeyJ' || event.code === 'KeyK'
      if (letter && !inReadingArea(event.target)) return
      const forward = event.code === 'KeyJ' || event.key === 'ArrowRight'
      const back = event.code === 'KeyK' || event.key === 'ArrowLeft'
      if (!forward && !back) return

      if (windowed) {
        shift(forward ? 1 : -1)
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
  }, [shift, windowed])

  return { open, shift, goToPage, scrollToPage, pageCards, span, leave }
}
