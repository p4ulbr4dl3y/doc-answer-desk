import { useCallback, useMemo, useState } from 'react'

/** Where the hidden entries are remembered: a preference of this browser, not of the account. */
export const DISMISSED_JOBS_KEY = 'ocrrag.queue.hidden'

function read(): string[] {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(DISMISSED_JOBS_KEY) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === 'string') : []
  } catch {
    // Private browsing, a locked-down kiosk or a hand-edited value: nothing is hidden.
    return []
  }
}

function write(ids: readonly string[]): void {
  try {
    if (ids.length === 0) window.localStorage.removeItem(DISMISSED_JOBS_KEY)
    else window.localStorage.setItem(DISMISSED_JOBS_KEY, JSON.stringify(ids))
  } catch {
    // A refused write is not a broken screen: the entries stay hidden for this tab.
  }
}

/**
 * The finished entries a reader cleared from the queue, kept across a reload.
 *
 * «Очистить завершённые» used to last until the next refresh: the list came back whole,
 * which reads as the button not having worked. The choice is a view of this browser — the
 * server's log is untouched, and «Показать все» brings every entry back.
 *
 * `jobs` is the server's list once it has answered. An id the server no longer holds is
 * not hidden — there is nothing to hide — and is left out of the next write, so the memory
 * holds at most what the queue holds and cannot grow.
 */
export function useDismissedJobs(jobs: readonly { job_id: string }[] | undefined) {
  const [stored, setStored] = useState<string[]>(read)
  const ids = useMemo(() => {
    if (!jobs) return stored
    const known = new Set(jobs.map((job) => job.job_id))
    return stored.filter((id) => known.has(id))
  }, [jobs, stored])

  const hide = useCallback(
    (more: readonly string[]) => {
      const next = [...new Set([...ids, ...more])]
      write(next)
      setStored(next)
    },
    [ids],
  )

  const showAll = useCallback(() => {
    write([])
    setStored([])
  }, [])

  return { ids, hide, showAll }
}
