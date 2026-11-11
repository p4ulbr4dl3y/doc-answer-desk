import { useCallback, useState } from 'react'

import { readDraft, writeDraft } from '@/lib/nav'

function initialDraft(key: string, seed: string | undefined): string {
  if (seed !== undefined && seed.length > 0) return seed
  if (typeof window === 'undefined') return ''
  return readDraft(window.sessionStorage, key)
}

/**
 * An unsent composer draft, kept in `sessionStorage` per screen or dialogue.
 *
 * Keying the in-memory state by `key` switches drafts on the first render when moving from
 * one dialogue to another, with no effect that paints the previous dialogue's text first.
 */
export function useDraft(key: string, seed?: string): [string, (value: string) => void] {
  const [entry, setEntry] = useState<{ key: string; seed?: string; value: string }>(() => ({
    key,
    seed,
    value: initialDraft(key, seed),
  }))

  const value =
    entry.key === key && (seed === undefined || seed === entry.seed)
      ? entry.value
      : initialDraft(key, seed)

  const setValue = useCallback(
    (next: string) => {
      setEntry({ key, seed, value: next })
      if (typeof window !== 'undefined') {
        writeDraft(window.sessionStorage, key, next)
      }
    },
    [key, seed],
  )

  return [value, setValue]
}
