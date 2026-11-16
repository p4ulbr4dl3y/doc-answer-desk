import { useMemo } from 'react'

import { usePages, useReview } from '@/api/queries'
import type { Block } from '@/lib/document'
import { pageBlocks, stripLeadingTitle } from '@/lib/document'
import { documentName, fileLabel, pagesLabel } from '@/lib/format'
import { readingSummary } from '@/lib/reading'

/** Below this many sheets, scrolling reaches every page and a jump form is furniture. */
export const PAGE_JUMP_MIN = 4

/**
 * The document as the screen reads it: the canonical pages, the server's report, and the
 * server-supplied scan, outline, and leading-title metadata.
 */
export function useDocumentPages({
  documentId,
  from,
  to,
}: {
  documentId: string
  from: number | undefined
  to: number | undefined
}) {
  const pages = usePages(documentId, from, to)
  const review = useReview(documentId)

  const name = documentName(pages.data ?? { display_name: '' })
  const title = name

  const canonical = useMemo(() => {
    const readings = new Map((pages.data?.readings ?? []).map((item) => [item.index, item]))
    const leadingBlockId = pages.data?.leading_title_block_id ?? ''
    const mapped = (pages.data?.pages ?? []).map((page) => ({
      page,
      blocks: pageBlocks(page).filter((block) => !leadingBlockId || block.id !== leadingBlockId),
      reading: readings.get(page.index),
    }))
    return leadingBlockId ? mapped : stripLeadingTitle(mapped, title)
  }, [pages.data, title])
  const blocks = useMemo<Block[]>(() => canonical.flatMap((item) => item.blocks), [canonical])
  const corrections = useMemo(() => review.data?.pages ?? [], [review.data])
  /** The server's count of pages a person has already corrected: what a re-read must keep. */
  const correctedCount = review.data?.corrected ?? 0
  const correctionsByPage = useMemo(
    () => new Map(corrections.map((page) => [page.index, page])),
    [corrections],
  )

  const pageCount = pages.data?.page_count ?? 0
  const multiPage = pageCount > 1
  const jumpable = pageCount > PAGE_JUMP_MIN

  const source = pages.data?.source_name?.trim() ?? ''
  const readings = pages.data?.readings ?? []
  const read = readings.length === pageCount ? readingSummary(readings) : ''
  const subtitle = [multiPage ? pagesLabel(0, pageCount - 1) : '', read].filter(Boolean).join(' · ')
  const label = pages.data?.file_label || fileLabel(source)
  const fromFile =
    Boolean(source) &&
    name !== 'Документ без названия' &&
    (name === label || name === fileLabel(pages.data?.source_name ?? ''))

  const mediaType = pages.data?.media_type ?? ''
  const canHoldScan = mediaType === 'application/pdf' || mediaType.startsWith('image/')
  const scanAvailable = canHoldScan && Boolean(pages.data?.has_scan)
  const serverOutline = pages.data?.outline ?? []

  return {
    pages,
    review,
    name,
    title,
    canonical,
    blocks,
    corrections,
    correctedCount,
    correctionsByPage,
    pageCount,
    multiPage,
    jumpable,
    source,
    subtitle,
    fromFile,
    serverOutline,
    scanAvailable,
    originalAvailable: canHoldScan,
  }
}
