import { useEffect, useMemo, useState } from 'react'

import { useDocumentFindQuery } from '@/api/queries'
import type { Block } from '@/lib/document'
import { findMatches } from '@/lib/find'

/**
 * Find in the text: one query, one hit at a time, and the marks the browser already drew.
 * Queries `/v1/documents/{id}/find` when `documentId` is given so windowed views and full
 * documents both benefit from server match resolution.
 */
export function useDocumentFind(blocks: Block[], windowed = false, documentId = '') {
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [hit, setHit] = useState(0)
  const localHits = useMemo(() => findMatches(blocks, query).length, [blocks, query])
  const serverFind = useDocumentFindQuery(documentId, query, searchOpen && Boolean(documentId))
  const hits = !windowed ? (serverFind.data?.total ?? localHits) : localHits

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
    serverMatches: serverFind.data?.matches ?? [],
    serverTotal: serverFind.data?.total,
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
