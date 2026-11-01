import { useEffect, useMemo } from 'react'

/**
 * A `blob:` URL for bytes fetched with the caller's token, revoked when they go away.
 *
 * A browser cannot attach a bearer token to an `<img src>`, so a scan arrives as a `Blob`
 * (ADR-0034). The URL is a second lifetime on top of react-query's cache: without the
 * cleanup, every page read in a long session would pin its WebP in memory.
 */
export function useBlobUrl(blob: Blob | undefined): string | undefined {
  const url = useMemo(() => (blob ? URL.createObjectURL(blob) : undefined), [blob])

  useEffect(() => {
    if (!url) return
    return () => URL.revokeObjectURL(url)
  }, [url])

  return url
}
