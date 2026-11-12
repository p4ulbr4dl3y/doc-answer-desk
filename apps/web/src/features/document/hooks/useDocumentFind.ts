import { useEffect, useMemo, useState } from 'react'

import type { Block } from '@/lib/document'
import { findMatches } from '@/lib/find'

/**
 * Find in the text: one query, one hit at a time, and the marks the browser already drew.
 *
 * The hit the counter is counting is the one the reader is being sent to, so it is the one
 * that must not look like the other hundred: the rest stay a soft wash and the current one
 * takes the full marker. It is set on the DOM because the search already walks the marks by
 * position — the ordinal is the DOM's, not a second index kept in parallel.
 */
export function useDocumentFind(
  blocks: Block[],
  /**
   * Whether the whole document is on screen. A window of two pages out of a hundred answers
   * the count about the window, so the count has to say so: «3 из 3 на этих страницах» is a
   * fact, «3 из 3» over a document of a hundred pages is a lie the reader can check by
   * scrolling.
   */
  windowed = false,
) {
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [hit, setHit] = useState(0)
  const hits = useMemo(() => findMatches(blocks, query).length, [blocks, query])

  useEffect(() => {
    if (!searchOpen) return
    const marks = Array.from(document.querySelectorAll<HTMLElement>('[data-hit]'))
    const current = Math.min(hit, Math.max(marks.length - 1, 0))
    marks.forEach((mark, index) => {
      if (index === current) mark.setAttribute('data-hit-current', 'true')
      else mark.removeAttribute('data-hit-current')
    })
  }, [searchOpen, query, hits, hit, blocks])

  function jump(index: number) {
    const marks = document.querySelectorAll<HTMLElement>('[data-hit]')
    if (marks.length === 0) return
    const next = ((index % marks.length) + marks.length) % marks.length
    marks[next]?.scrollIntoView({ block: 'center', inline: 'center' })
    setHit(next)
  }

  // A new query starts from its first match, not from wherever the reader was.
  useEffect(() => {
    if (query.trim().length < 2) return
    const frame = requestAnimationFrame(() => jump(0))
    return () => cancelAnimationFrame(frame)
  }, [query])

  /** The two ways out of the field: the close button and Escape both forget the query. */
  function close() {
    setSearchOpen(false)
    setQuery('')
  }

  function toggle() {
    setSearchOpen((open) => !open)
    if (searchOpen) setQuery('')
  }

  return {
    query,
    setQuery,
    hits,
    hit,
    setHit,
    searchOpen,
    setSearchOpen,
    toggle,
    close,
    jump,
    windowed,
  }
}
