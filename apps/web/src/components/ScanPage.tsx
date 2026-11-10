import { useEffect, useMemo, useRef, useState } from 'react'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { bboxFraction, type FractionRect } from '@/lib/bbox'
import { useBlobUrl } from '@/hooks/useBlobUrl'
import { ApiError } from '@/lib/errors'
import { pageLabel } from '@/lib/format'
import { regionBox, type RegionBox } from '@/lib/region'

import { ScanViewer } from './ScanViewer'
import { ErrorNotice, Spinner } from './ui'

/**
 * Take the pointer even when it leaves the scan.
 *
 * jsdom has no pointer capture, and the drag is geometry that `lib/region` proves on its
 * own, so a test may render this surface without a browser holding the pointer.
 */
function capturePointer(target: Element, pointerId: number) {
  const element = target as Element & { setPointerCapture?: (id: number) => void }
  try {
    element.setPointerCapture?.(pointerId)
  } catch {
    // The browser refuses to capture a pointer it does not know (a synthetic event, a
    // pointer already released). The drag still tracks inside the scan, which is where a
    // person draws anyway, so there is nothing to repair and nothing to say.
  }
}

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
  region = null,
  onSelectRegion,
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
  /** The rectangle this page already had read, in page units, so it stays on the scan. */
  region?: RegionBox | null
  /** Offered only where a page can be corrected: reading a region exists to fix a page. */
  onSelectRegion?: (box: RegionBox) => void
}) {
  const image = usePageImage(documentId, page.index)
  const url = useBlobUrl(image.data)
  const [hovered, setHovered] = useState<{ id: string; text: string } | null>(null)
  const [expanded, setExpanded] = useState(false)
  /** The drag in progress, in page fractions; `null` between drags. */
  const [drag, setDrag] = useState<{ from: FractionRect; to: FractionRect } | null>(null)
  /* The same drag in a ref: pointer events of one gesture can arrive before React has
     re-rendered, and reading the drag from state would then be reading `null`. */
  const dragRef = useRef<{ from: FractionRect; to: FractionRect } | null>(null)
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

  const selected = region ? bboxFraction([region.x0, region.y0, region.x1, region.y1], page) : null

  /** Where the pointer is on the raster, as a fraction of the page. */
  function point(event: React.PointerEvent<HTMLElement>): FractionRect {
    const rect = event.currentTarget.getBoundingClientRect()
    const clamp = (value: number) => Math.min(1, Math.max(0, value))
    return {
      x: rect.width > 0 ? clamp((event.clientX - rect.left) / rect.width) : 0,
      y: rect.height > 0 ? clamp((event.clientY - rect.top) / rect.height) : 0,
      width: 0,
      height: 0,
    }
  }

  function boxBetween(a: FractionRect, b: FractionRect): FractionRect {
    const x = Math.min(a.x, b.x)
    const y = Math.min(a.y, b.y)
    return { x, y, width: Math.abs(a.x - b.x), height: Math.abs(a.y - b.y) }
  }

  // A drag that covers a few pixels is a click on the scan, not a region: reading a smudge
  // costs a model call and answers with nothing. The server refuses it too; refusing here
  // keeps a stray click from looking like a broken button.
  const dragged = drag ? boxBetween(drag.from, drag.to) : null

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

      {url ? (
        <figure
          onClick={expandable && !onSelectRegion ? () => setExpanded(true) : undefined}
          data-region-select={onSelectRegion ? 'true' : undefined}
          onPointerDown={
            onSelectRegion
              ? (event) => {
                  capturePointer(event.currentTarget, event.pointerId)
                  const at = point(event)
                  dragRef.current = { from: at, to: at }
                  setHovered(null)
                  setDrag(dragRef.current)
                }
              : undefined
          }
          onPointerMove={
            onSelectRegion
              ? (event) => {
                  if (!dragRef.current) return
                  dragRef.current = { from: dragRef.current.from, to: point(event) }
                  setDrag(dragRef.current)
                }
              : undefined
          }
          onPointerUp={
            onSelectRegion
              ? (event) => {
                  const started = dragRef.current
                  dragRef.current = null
                  setDrag(null)
                  if (!started) return
                  const box = regionBox(page, started.from, point(event))
                  if (box) onSelectRegion(box)
                }
              : undefined
          }
          className={`group relative overflow-hidden ${
            flat ? '' : 'border border-rule bg-paper'
          } ${expandable && !onSelectRegion ? 'cursor-zoom-in' : ''} ${
            onSelectRegion ? 'cursor-crosshair touch-none' : ''
          }`}
        >
          <img
            src={url}
            alt={`Скан, ${pageLabel(page.index, page.index)}`}
            className="block w-full"
            data-scan-image="true"
          />
          {/* The control sits on the pixels it enlarges, not in a row above them: a row of
              its own pushed the scan 44px below the text beside it, and two panes that
              promise to show the same page started on different lines. */}
          {expandable ? (
            <button
              ref={expandRef}
              type="button"
              /* The figure below starts a region drag from a pointer down; the button is
                 a control, so the drag must not begin under it. */
              onPointerDown={(event) => event.stopPropagation()}
              onClick={(event) => {
                event.stopPropagation()
                setExpanded(true)
              }}
              /* On a desktop the pill stays out of the way until the pointer or the
                 keyboard arrives: the scan is evidence, and a badge sitting on the page's
                 own ink is furniture on top of the thing being read. A touch screen has no
                 hover to reveal it, so there it is simply there. */
              className="absolute right-2 top-2 z-10 inline-flex min-h-11 items-center gap-1 rounded-control border border-rule bg-sheet px-2 text-caption text-ink-soft transition-[opacity,color] duration-150 ease-out-quick can-hover:text-ink hoverable:opacity-0 hoverable:group-hover:opacity-100 hoverable:group-focus-within:opacity-100 md:min-h-8"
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
          ) : null}
          {boxes.length > 0 || onSelectRegion || selected ? (
            <svg
              viewBox="0 0 1 1"
              preserveAspectRatio="none"
              role="group"
              aria-label="Распознанный текст на странице"
              className="absolute inset-0 h-full w-full"
            >
              {boxes.map(({ block, rect }) => {
                const highlighted = active.has(block.block_id)
                // A stale hover survives the switch into selecting (the pointer is still
                // over the same line), so the guard is on the mode, not on the state.
                const underCursor = !onSelectRegion && hovered?.id === block.block_id
                return (
                  <rect
                    key={block.block_id}
                    id={`block-${block.block_id}`}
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
                    className={onSelectRegion ? undefined : 'cursor-help'}
                    /* A person drawing a rectangle is asking a different question than a
                       person pointing at a line: two highlights at once would answer both
                       and make the rectangle they are drawing the harder one to see. */
                    onMouseEnter={
                      onSelectRegion
                        ? undefined
                        : () => setHovered({ id: block.block_id, text: block.text })
                    }
                    onMouseLeave={onSelectRegion ? undefined : () => setHovered(null)}
                  >
                    <title>{block.text}</title>
                  </rect>
                )
              })}
              {dragged && dragged.width > 0 && dragged.height > 0 ? (
                <rect
                  data-region-drag="true"
                  x={dragged.x}
                  y={dragged.y}
                  width={dragged.width}
                  height={dragged.height}
                  fill="var(--color-scan-active)"
                  stroke="var(--color-scan-edge)"
                  strokeDasharray="4 3"
                  strokeWidth={1}
                  vectorEffect="non-scaling-stroke"
                  className="pointer-events-none"
                />
              ) : null}
              {selected && !dragged ? (
                <rect
                  data-region-box="true"
                  x={selected.x}
                  y={selected.y}
                  width={selected.width}
                  height={selected.height}
                  fill="none"
                  stroke="var(--color-scan-edge)"
                  strokeDasharray="4 3"
                  strokeWidth={1.5}
                  vectorEffect="non-scaling-stroke"
                  className="pointer-events-none"
                />
              ) : null}
            </svg>
          ) : null}
          {hovered ? (
            <p
              data-hover-text="true"
              className="pointer-events-none absolute inset-x-0 bottom-0 max-h-24 overflow-hidden bg-ink/90 px-2 py-1 text-caption text-sheet"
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
