import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import type { LiveTurn, useSession } from '@/api/queries'
import { useScrolledPast } from '@/hooks/useScrolledPast'
import { isReload, rememberPlace, takePlace } from '@/lib/nav'
import { atEnd, followOnLoad } from '@/lib/scroll'

/**
 * Where the reader is in a dialogue, and keeping them there.
 *
 * A conversation grows at the bottom and at the top: new answers arrive under the reader,
 * and an older page is inserted above them. Neither may move the place they chose. The rule
 * is therefore explicit — follow the end only while the reader is already at the end, and
 * give back exactly the height that arrived above them.
 */
export function useSessionScroll({
  sessionId,
  detail,
  messageCount,
  lastSeq,
  live,
  allowed,
}: {
  sessionId: string
  detail: ReturnType<typeof useSession>
  messageCount: number
  lastSeq: number | undefined
  live: LiveTurn | null
  allowed: boolean
}) {
  // The composer floats over the conversation on a phone, so the page needs exactly as much
  // room at the end as the composer covers. A fixed spacer cannot know that: a chip row
  // makes the composer taller, and the last answer would hide behind it.
  const [composerGap, setComposerGap] = useState(0)
  const endRef = useRef<HTMLDivElement | null>(null)
  /** The turns themselves, measured to decide whether the index is earned. */
  const messagesRef = useRef<HTMLDivElement | null>(null)
  const composerRef = useRef<HTMLDivElement | null>(null)
  // Follow the answer only while the reader is already at the end. Scrolling up to reread
  // an earlier turn must not be undone by the next streamed token. `null` means the
  // question has not been answered yet: the place is the reader's until the dialogue
  // arrives — a reload restores them to where they were, and that place is not the end.
  const stick = useRef<boolean | null>(null)
  /** The page height before older messages were asked for, so the insert below is still. */
  const earlier = useRef<{ height: number; pages: number } | null>(null)
  /** The place a reload is owed, taken from the tab and spent before the first paint. */
  const place = useRef<number | null>(null)
  /** Which dialogue has already chosen whether its reader follows the end. */
  const decidedFor = useRef<string | null>(null)

  // The title and its block, so a strip of chrome can tell whether it still has to name the
  // dialogue. A phone has no margin to keep the index in, and a 6000-pixel column printed
  // its name exactly once — at the top, where nobody reading is.
  const headerRef = useRef<HTMLDivElement>(null)
  const titleGone = useScrolledPast(headerRef)

  // The composer is fixed above the tab bar; `main` already reserves part of that space, so
  // the spacer covers the rest and follows the composer when it grows.
  useLayoutEffect(() => {
    const node = composerRef.current
    if (!node) return
    const main = node.closest('main')
    const measure = () => {
      // Hidden behind an open source on a phone: keep the last gap for when it returns.
      if (node.getBoundingClientRect().height === 0) return
      const reserved = main ? Number.parseFloat(getComputedStyle(main).paddingBottom) || 0 : 0
      const covered = window.innerHeight - node.getBoundingClientRect().top
      setComposerGap(Math.max(0, Math.round(covered - reserved)))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    window.addEventListener('resize', measure)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [allowed])

  // "Near the end" is measured from the last pixel of the page, so a tall answer still
  // counts as being read to the end, and a reader who scrolled up is left alone.
  useEffect(() => {
    const root = document.documentElement
    function follow() {
      stick.current = atEnd(window.scrollY, root.scrollHeight, window.innerHeight)
    }
    window.addEventListener('scroll', follow, { passive: true })
    return () => window.removeEventListener('scroll', follow)
  }, [])

  // A new dialogue asks the question again: its place is decided when it arrives. A reload
  // asks for the paragraph the reader was in, and takes it back once the page has arrived —
  // this router owns the window, so the browser restores the top, not the place.
  useEffect(() => {
    // One decision per dialogue. An effect that runs twice — the strict mode of development
    // does exactly that — must not spend the place and then forget it.
    if (decidedFor.current === sessionId) return
    decidedFor.current = sessionId
    stick.current = null
    place.current = null
    const restored = isReload(
      typeof performance !== 'undefined'
        ? (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined)
            ?.type
        : undefined,
    )
      ? takePlace(window.sessionStorage, sessionId)
      : null
    if (restored !== null) {
      place.current = restored
      stick.current = false
    }
  }, [sessionId])

  // The place is taken before paint, so the reader never sees the top of the dialogue they
  // are not at.
  useLayoutEffect(() => {
    if (place.current === null || messageCount === 0) return
    window.scrollTo(0, place.current)
    place.current = null
  }, [messageCount])

  // Written on the way out: a reload is the only reader of it.
  useEffect(() => {
    function keep() {
      rememberPlace(window.sessionStorage, { sessionId, y: Math.round(window.scrollY) })
    }
    window.addEventListener('pagehide', keep)
    return () => window.removeEventListener('pagehide', keep)
  }, [sessionId])

  // Decided once, on the first page, and before the effect that would scroll: a reload
  // restores the reader to the middle of a long dialogue, and the answer landing after it
  // must not pull them off the place they chose.
  useEffect(() => {
    if (stick.current !== null || messageCount === 0) return
    const root = document.documentElement
    stick.current = followOnLoad(window.scrollY, root.scrollHeight, window.innerHeight)
  }, [messageCount])

  // An older page is inserted above the reader. The browser's own anchoring would hold the
  // place on Chrome and does nothing on Safari, and a page that has `overflow-anchor: none`
  // anywhere above loses it too — so the shift is ours: measure the page, and give back
  // exactly the height that arrived.
  useLayoutEffect(() => {
    const before = earlier.current
    if (!before) return
    const pages = detail.data?.pages.length ?? 0
    if (pages === before.pages) return
    earlier.current = null
    const grown = document.documentElement.scrollHeight - before.height
    if (grown > 0) window.scrollBy(0, grown)
  }, [detail.data?.pages.length])

  useEffect(() => {
    if (detail.isError) earlier.current = null
  }, [detail.isError])

  // Follow new answers. Loading older pages does not change the last seq, so the reader
  // stays where they were instead of being thrown to the bottom.
  useEffect(() => {
    if (stick.current !== true) return
    // A link to a question asks for that question, not for the end of the dialogue; the
    // index writes these links, so they have to survive the page that writes them.
    if (/^#turn-\d+$/.test(window.location.hash)) return
    const frame = requestAnimationFrame(() => {
      endRef.current?.scrollIntoView({ block: 'nearest' })
    })
    return () => cancelAnimationFrame(frame)
  }, [lastSeq, live?.text.length, live?.steps.length])

  /** Older messages arrive above the reader: the handler records the height they land on. */
  function loadEarlier() {
    if (earlier.current) return
    earlier.current = {
      height: document.documentElement.scrollHeight,
      pages: detail.data?.pages.length ?? 0,
    }
    void detail.fetchNextPage()
  }

  /** Sending is a deliberate jump to the answer that is about to arrive. */
  function follow() {
    stick.current = true
    if (/^#turn-\d+$/.test(window.location.hash)) {
      window.history.replaceState(null, '', window.location.pathname + window.location.search)
    }
    endRef.current?.scrollIntoView({ block: 'nearest' })
  }

  return {
    composerGap,
    composerRef,
    endRef,
    messagesRef,
    headerRef,
    titleGone,
    loadEarlier,
    follow,
  }
}
