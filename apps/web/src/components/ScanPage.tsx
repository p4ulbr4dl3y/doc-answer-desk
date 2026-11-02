import { useEffect, useMemo, useRef, useState } from 'react'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { bboxFraction } from '@/lib/bbox'
import { useBlobUrl } from '@/lib/blobUrl'
import { ApiError } from '@/lib/errors'
import { pageLabel } from '@/lib/format'

import { ScanViewer } from './ScanViewer'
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
  expandable = false,
  flat = false,
  scrollToActive = true,
}: {
  documentId: string
  page: Page
  activeBlockIds?: readonly string[]
  /** Opens the page in a viewer that zooms: fitted to a phone, a scan is a thumbnail. */
  expandable?: boolean
  /** Inside a page sheet the scan needs no frame of its own. */
  flat?: boolean
  /** A split follows the text itself; scrolling to the active box would fight that. */
  scrollToActive?: boolean
}) {
  const image = usePageImage(documentId, page.index)
  const url = useBlobUrl(image.data)
  const [hovered, setHovered] = useState<{ id: string; text: string } | null>(null)
  const [expanded, setExpanded] = useState(false)
  const expandRef = useRef<HTMLButtonElement | null>(null)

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
    if (!scrollToActive || !url || !firstActive) return
    const frame = requestAnimationFrame(() =>
      activeRef.current?.scrollIntoView({ block: 'nearest' }),
    )
    return () => cancelAnimationFrame(frame)
  }, [scrollToActive, url, firstActive])

  return (
    <div className="space-y-2" data-scan-page={page.index}>
      {image.isPending ? <Spinner label="Загружаю скан…" /> : null}

      {image.isError ? (
        gone ? (
          <p className="border border-rule bg-paper px-3 py-2 text-small text-ink-soft">
            Скана этой страницы нет: документ добавлен как текст. Текст рядом остаётся доступным.
          </p>
        ) : (
          <ErrorNotice
            error={image.error}
            title="Скан не загрузился"
            onRetry={() => void image.refetch()}
          />
        )
      ) : null}

      {expandable ? (
        <div className="flex justify-end">
          <button
            ref={expandRef}
            type="button"
            onClick={() => setExpanded(true)}
            className="inline-flex min-h-9 items-center gap-1 rounded-control px-1 text-caption text-ink-soft transition-colors hover:text-ink"
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="size-3.5"
              aria-hidden="true"
            >
              <path d="M9 3H3v6M15 21h6v-6M21 9V3h-6M3 15v6h6" />
            </svg>
            Развернуть
          </button>
        </div>
      ) : null}
      {url ? (
        <figure
          onClick={expandable ? () => setExpanded(true) : undefined}
          className={`relative overflow-hidden ${
            flat ? '' : 'border border-rule bg-paper'
          } ${expandable ? 'cursor-zoom-in' : ''}`}
        >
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
                        ? 'var(--color-scan-active)'
                        : underCursor
                          ? 'var(--color-scan-hover)'
                          : 'transparent'
                    }
                    stroke={
                      highlighted
                        ? 'var(--color-scan-edge)'
                        : underCursor
                          ? 'var(--color-scan-hint)'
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
              className="pointer-events-none absolute inset-x-0 bottom-0 max-h-24 overflow-hidden bg-ink/90 px-2 py-1 text-caption leading-snug text-sheet"
            >
              {hovered.text}
            </p>
          ) : null}
        </figure>
      ) : null}

      {expanded && url ? (
        <ScanViewer
          src={url}
          alt={`Скан, ${pageLabel(page.index, page.index)}`}
          caption={`Скан, ${pageLabel(page.index, page.index)}`}
          onClose={() => {
            setExpanded(false)
            // The overlay is gone: the control that opened it takes the focus back.
            expandRef.current?.focus()
          }}
        />
      ) : null}

      {activeBlockIds.length > 0 && !marked && url ? (
        <p className="text-caption text-ink-faint">
          Фрагмент, из которого взята цитата, не удалось отметить на этой странице.
        </p>
      ) : null}
    </div>
  )
}
