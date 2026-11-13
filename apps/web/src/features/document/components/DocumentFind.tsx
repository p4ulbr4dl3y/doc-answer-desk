import { FindBar } from './FindBar'

import type { useDocumentFind } from '../hooks/useDocumentFind'

/**
 * The find capsule as the document wires it.
 *
 * The screen composing this had thirteen lines of prop-passing in the middle of its layout,
 * and one rule hidden among them: a new word starts at its first match, not at wherever the
 * reader had walked to. The rule belongs with the capsule (ADR-0060).
 */
export function DocumentFind({
  find,
  deadEnd = false,
}: {
  find: ReturnType<typeof useDocumentFind>
  /** Nothing matched here; the strip below offers the same word over the corpus. */
  deadEnd?: boolean
}) {
  if (!find.searchOpen) return null
  return (
    <FindBar
      query={find.query}
      hits={find.hits}
      hit={find.hit}
      windowed={find.windowed}
      onQuery={(value) => {
        find.setHit(0)
        find.setQuery(value)
      }}
      onJump={find.jump}
      onClose={find.close}
      deadEnd={deadEnd}
    />
  )
}
