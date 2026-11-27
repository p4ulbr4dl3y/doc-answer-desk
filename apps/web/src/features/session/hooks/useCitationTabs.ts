import type { useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'

import type { Citation } from '@/api/types'
import { citationKey } from '@/lib/citation'
import { KEEP_PLACE } from '@/lib/nav'

/**
 * The source tabs beside a dialogue, kept in the address bar.
 *
 * A tab is a link, not a component's state: the same dialogue can be reopened with both
 * sources on screen, and a reload returns to the one that was read. Closing the last tab
 * gives the keyboard back to the citation that opened it instead of dropping the reader at
 * the top of the page.
 */
export function useCitationTabs({
  sessionId,
  navigate,
  open,
  tab,
  byKey,
}: {
  sessionId: string
  navigate: ReturnType<typeof useNavigate>
  open: string[] | undefined
  tab: string | undefined
  byKey: Map<string, Citation>
}) {
  const lastClosed = useRef<string | null>(null)
  const openCount = useRef(0)

  // A hand-edited link can spell `open` as a single string; only the list form opens tabs.
  const openKeys = Array.isArray(open) ? open : []
  // The list below each answer marks the rows the panel is showing: the panel counts from
  // the answer, and the list has to agree with it without the reader counting.
  const openKeySet = useMemo(() => {
    const set = new Set<string>()
    for (const key of Array.isArray(open) ? open : []) {
      set.add(key)
      const citation = byKey.get(key)
      if (citation) set.add(citationKey(citation))
    }
    return set
  }, [open, byKey])
  const openCitations = openKeys
    .map((key) => byKey.get(key))
    .filter((citation): citation is Citation => citation !== undefined)
  const activeKey = openCitations.some((citation) => {
    const key = citationKey(citation)
    return (
      key === tab || `${citation.document_id}:${citation.page_from}:${citation.page_to}` === tab
    )
  })
    ? (tab ?? null)
    : openCitations.length > 0
      ? citationKey(openCitations[openCitations.length - 1]!)
      : null

  // Closing the last tab returns the reader to the source they came from.
  useEffect(() => {
    if (openCitations.length > 0) {
      openCount.current = openCitations.length
      return
    }
    if (openCount.current > 0 && lastClosed.current) {
      const selector = `[data-citation-key="${lastClosed.current}"]`
      document.querySelector<HTMLElement>(selector)?.focus()
      openCount.current = 0
    }
  }, [openCitations.length])

  function openCitation(citation: Citation) {
    const key = citationKey(citation)
    const next = openKeys.includes(key) ? openKeys : [...openKeys, key]
    lastClosed.current = key
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, open: next, tab: key }),
      ...KEEP_PLACE,
    })
  }

  function closeCitation(key: string) {
    const next = openKeys.filter((value) => value !== key)
    lastClosed.current = key
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({
        ...prev,
        open: next.length > 0 ? next : undefined,
        tab: next.length > 0 ? next[next.length - 1] : undefined,
      }),
      ...KEEP_PLACE,
    })
  }

  function closeDock() {
    if (activeKey) lastClosed.current = activeKey
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, open: undefined, tab: undefined }),
      ...KEEP_PLACE,
    })
  }

  return { openKeySet, openCitations, activeKey, openCitation, closeCitation, closeDock }
}
