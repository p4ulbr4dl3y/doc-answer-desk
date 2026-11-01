import { useEffect, useMemo, useRef, useState } from 'react'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { bboxFraction } from '@/lib/bbox'
import { useBlobUrl } from '@/lib/blobUrl'
import { ApiError } from '@/lib/errors'
import { pageLabel } from '@/lib/format'

import { ErrorNotice, Spinner } from './ui'

/**
 * The scan itself, with the OCR geometry drawn on top.
 *
 * Every block is a transparent box in page fractions, so the overlay follows the raster
 * whatever `max_side` produced it. Blocks named by a citation are outlined; the rest only
 * reveal themselves on hover, and the hover text is the OCR's own words, not a re-read.
 */
export function ScanPage({
  documentId,
  page,
  activeBlockIds = [],
}: {
  documentId: string
  page: Page
  activeBlockIds?: readonly string[]
}) {
  const image = usePageImage(documentId, page.index)
  const url = useBlobUrl(image.data)
  const [hovered, setHovered] = useState<{ id: string; text: string } | null>(null)

  const boxes = useMemo(
    () =>
      page.blocks.flatMap((block) => {
        const rect = bboxFraction(block.bbox, page)
        return rect ? [{ block, rect }] : []
      }),
    [page],
  )

  const active = useMemo(() => new Set(activeBlockIds), [activeBlockIds])
  const marked = boxes.some(({ block }) => active.has(block.block_id))
  const firstActive = boxes.find(({ block }) => active.has(block.block_id))?.block.block_id
  const activeRef = useRef<SVGRectElement | null>(null)
  const gone = image.error instanceof ApiError && [410, 415].includes(image.error.status)

  // A page can be taller than the dock. Bring the cited line into view instead of making
  // the reader hunt for an amber frame somewhere below the fold.
  useEffect(() => {
    if (!url || !firstActive) return
    const frame = requestAnimationFrame(() =>
      activeRef.current?.scrollIntoView({ block: 'nearest' }),
    )
    return () => cancelAnimationFrame(frame)
  }, [url, firstActive])

  return (
    <div className="space-y-2" data-scan-page={page.index}>
      {image.isPending ? <Spinner label="Загружаю скан…" /> : null}

      {image.isError ? (
        gone ? (
          <p className="rounded-lg border border-neutral-200 bg-neutral-50 px-3 py-2 text-sm text-neutral-600">
            Скана этой страницы нет: документ распознан по тексту. Текст рядом остаётся доступным.
          </p>
        ) : (
          <ErrorNotice
            error={image.error}
            title="Скан не загрузился"
            onRetry={() => void image.refetch()}
          />
        )
      ) : null}

      {url ? (
        <figure className="relative overflow-hidden rounded-lg border border-neutral-200 bg-neutral-50">
          <img
            src={url}
            alt={`Скан, ${pageLabel(page.index, page.index)}`}
            className="block w-full"
            data-scan-image="true"
          />
          {boxes.length > 0 ? (
            <svg
              viewBox="0 0 1 1"
              preserveAspectRatio="none"
              role="group"
              aria-label="Распознанный текст на странице"
              className="absolute inset-0 h-full w-full"
            >
              {boxes.map(({ block, rect }) => {
                const highlighted = active.has(block.block_id)
                const underCursor = hovered?.id === block.block_id
                return (
                  <rect
                    key={block.block_id}
                    ref={block.block_id === firstActive ? activeRef : undefined}
                    x={rect.x}
                    y={rect.y}
                    width={rect.width}
                    height={rect.height}
                    data-block-id={block.block_id}
                    data-active={highlighted ? 'true' : undefined}
                    fill={
                      highlighted
                        ? 'rgba(251, 191, 36, 0.35)'
                        : underCursor
                          ? 'rgba(23, 23, 23, 0.06)'
                          : 'transparent'
                    }
                    stroke={
                      highlighted
                        ? 'rgb(245, 158, 11)'
                        : underCursor
                          ? 'rgba(82, 82, 82, 0.6)'
                          : 'transparent'
                    }
                    strokeWidth={highlighted ? 2 : 1}
                    vectorEffect="non-scaling-stroke"
                    className="cursor-help"
                    onMouseEnter={() => setHovered({ id: block.block_id, text: block.text })}
                    onMouseLeave={() => setHovered(null)}
                  >
                    <title>{block.text}</title>
                  </rect>
                )
              })}
            </svg>
          ) : null}
          {hovered ? (
            <p
              data-hover-text="true"
              className="pointer-events-none absolute inset-x-0 bottom-0 max-h-24 overflow-hidden bg-neutral-900/85 px-2 py-1 text-xs leading-snug text-white"
            >
              {hovered.text}
            </p>
          ) : null}
        </figure>
      ) : null}

      {activeBlockIds.length > 0 && !marked && url ? (
        <p className="text-xs text-neutral-500">
          Фрагмент, из которого взята цитата, не удалось отметить на этой странице.
        </p>
      ) : null}
    </div>
  )
}
