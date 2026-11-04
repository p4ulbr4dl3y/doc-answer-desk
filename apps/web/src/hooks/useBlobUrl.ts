import { useEffect, useMemo } from 'react'

/**
 * A `blob:` URL for bytes fetched with the caller's token, revoked when they go away.
 *
 * A browser cannot attach a bearer token to an `<img src>`, so a scan arrives as a `Blob`
 * (ADR-0034). The URL is a second lifetime on top of react-query's cache: without the
 * cleanup, every page read in a long session would pin its WebP in memory.
 */

/** Revocations waiting for the next tick, keyed by URL, so a remount can cancel one. */
const pending = new Map<string, ReturnType<typeof setTimeout>>()

export function useBlobUrl(blob: Blob | undefined): string | undefined {
  const url = useMemo(() => (blob ? URL.createObjectURL(blob) : undefined), [blob])

  useEffect(() => {
    if (!url) return
    const waiting = pending.get(url)
    if (waiting !== undefined) {
      clearTimeout(waiting)
      pending.delete(url)
    }
    return () => {
      // The revoke is deferred by a tick: React mounts, cleans up and mounts again in
      // development, and a URL revoked in that gap leaves a broken image on screen.
      const handle = setTimeout(() => {
        pending.delete(url)
        URL.revokeObjectURL(url)
      }, 0)
      pending.set(url, handle)
    }
  }, [url])

  return url
}
