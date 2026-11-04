import { useMemo } from 'react'

import { pageHasNoRaster, usePageRaster, usePages, useReview } from '@/api/queries'
import type { Block } from '@/lib/document'
import { pageBlocks, stripLeadingTitle } from '@/lib/document'
import { documentName, pagesLabel } from '@/lib/format'

/** Below this many sheets, scrolling reaches every page and a jump form is furniture. */
export const PAGE_JUMP_MIN = 4

/**
 * The document as the screen reads it: the canonical pages, the server's report, and the
 * one cheap question that says whether there is a scan behind them.
 *
 * The canonical pages are the document; the reader renders them as they were OCR'd. The copy
 * of the title the OCR left as the first heading is dropped here, in the page list, not in
 * the render: a page emptied by that copy has to be told apart from a page that never had
 * text, or it renders as a bare sheet with a page number and nothing else.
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

  // The heading the OCR read is the document's own name; the upload's title is usually a
  // file name and belongs in the subtitle, where provenance belongs.
  const name = documentName(
    pages.data ?? {
      document_id: documentId,
      title: '',
      source_name: '',
      source: '',
    },
  )
  const heading = pages.data?.heading?.trim() ?? ''
  const title = heading || name

  const canonical = useMemo(
    () =>
      stripLeadingTitle(
        (pages.data?.pages ?? []).map((page) => ({ page, blocks: pageBlocks(page) })),
        title,
      ),
    [pages.data, title],
  )
  const blocks = useMemo<Block[]>(() => canonical.flatMap((item) => item.blocks), [canonical])
  const corrections = useMemo(() => review.data?.pages ?? [], [review.data])
  /** The server's count of pages a person has already corrected: what a re-read must keep. */
  const correctedCount = review.data?.corrected ?? 0
  const correctionsByPage = useMemo(
    () => new Map(corrections.map((page) => [page.index, page])),
    [corrections],
  )

  const pageCount = pages.data?.page_count ?? 0
  // A one-page document has nothing to page through: the window form, the "whole document"
  // reset and the page arrows would all be controls without a job.
  const multiPage = pageCount > 1
  /*
    A jump form earns its place only when the document is longer than the screen can show
    at once. Under that, the reader is one flick away from any page and the popover has
    exactly one place it could send them — with the count printed above the text anyway.
  */
  const jumpable = pageCount > PAGE_JUMP_MIN

  // A page number is a way to move through a document, not a fact about a one-page one.
  // The stored file name is not a subtitle: the reader is already inside the document, and
  // `ecology__mnr-gov-ru__2026-04-006189c2.pdf` under the heading says nothing they can use.
  // It stays reachable through the actions, where it is a copy, not a caption.
  const source = pages.data?.source_name?.trim() ?? ''
  const subtitle = multiPage ? pagesLabel(0, pageCount - 1) : ''
  // No heading, no title, only a stored file: the name on screen is a key, so it is set
  // in mono. Serif is the document's own words; mono is ours.
  const fromFile = !heading && Boolean(source) && name !== 'Документ без названия'

  const mediaType = pages.data?.media_type ?? ''
  // A format that can hold a scan is not the same as a document that has one: a text
  // import of a PDF has pages and blocks and no raster. One cheap render settles it, and
  // the answer hides the switch rather than leaving a mode that only reports its absence.
  // Nothing is offered before that answer: while the probe is pending every page would ask
  // for its own raster, so a corpus without scans paid one 410 per page. One question per
  // document is the whole point.
  const rasterProbe = usePageRaster(documentId, canonical[0]?.page.index ?? -1)
  const canHoldScan = mediaType === 'application/pdf' || mediaType.startsWith('image/')
  const scanAvailable = canHoldScan && rasterProbe.isSuccess
  // A probe that failed for a reason other than "there is no raster" is not a verdict
  // about the document: the scan may be there and the server unable to render it right
  // now. Staying silent would leave the reader believing the page has no image at all.
  const rasterBroken = canHoldScan && rasterProbe.isError && !pageHasNoRaster(rasterProbe.error)

  return {
    pages,
    review,
    name,
    heading,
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
    rasterProbe,
    scanAvailable,
    rasterBroken,
  }
}
