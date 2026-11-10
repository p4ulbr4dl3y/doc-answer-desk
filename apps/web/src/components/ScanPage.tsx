import { useEffect, useMemo, useRef, useState } from 'react'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { bboxFraction, type FractionRect } from '@/lib/bbox'
import { useBlobUrl } from '@/hooks/useBlobUrl'
import { ApiError } from '@/lib/errors'
import { pageLabel } from '@/lib/format'
import { BLOCK_TYPE_WORD } from '@/lib/corrections'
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
  onEditBlock,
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
  /** Quick entry into the layout editor focused on a specific block. */
  onEditBlock?: (blockId: string) => void
}) {
  const image = usePageImage(documentId, page.index)
  const url = useBlobUrl(image.data)
  const [hovered, setHovered] = useState<{ id: string; type: string; rect: FractionRect } | null>(
    null,
  )
  const [expanded, setExpanded] = useState(false)
  /** The drag in progress, in page fractions; `null` between drags. */
  const [drag, setDrag] = useState<{ from: FractionRect; to: FractionRect } | null>(null)
  /* The same drag in a ref: pointer events of one gesture can arrive before React has
     re-rendered, and reading the drag from state would then be reading `null`. */
  const dragRef = useRef<{ from: FractionRect; to: FractionRect } | null>(null)
  const downPosRef = useRef<{
    clientX: number
    clientY: number
    at: FractionRect
    pointerId: number
  } | null>(null)
  const hoverTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const expandRef = useRef<HTMLButtonElement | null>(null)

  function clearHoverTimeout() {
    if (hoverTimeoutRef.current) {
      clearTimeout(hoverTimeoutRef.current)
      hoverTimeoutRef.current = null
    }
  }

  function scheduleClearHover() {
    clearHoverTimeout()
    hoverTimeoutRef.current = setTimeout(() => {
      setHovered(null)
    }, 180)
  }

  useEffect(() => {
    return () => {
      clearHoverTimeout()
    }
  }, [])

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
                  const at = point(event)
                  downPosRef.current = {
                    clientX: event.clientX,
                    clientY: event.clientY,
                    at,
                    pointerId: event.pointerId,
                  }
                  dragRef.current = null
                }
              : undefined
          }
          onPointerMove={
            onSelectRegion
              ? (event) => {
                  if (!downPosRef.current) return
                  const dx = event.clientX - downPosRef.current.clientX
                  const dy = event.clientY - downPosRef.current.clientY
                  if (Math.hypot(dx, dy) > 6) {
                    if (!dragRef.current) {
                      capturePointer(event.currentTarget, downPosRef.current.pointerId)
                      clearHoverTimeout()
                      setHovered(null)
                    }
                    dragRef.current = { from: downPosRef.current.at, to: point(event) }
                    setDrag(dragRef.current)
                  }
                }
              : undefined
          }
          onPointerUp={
            onSelectRegion
              ? (event) => {
                  const started = dragRef.current
                  const down = downPosRef.current
                  downPosRef.current = null
                  dragRef.current = null
                  setDrag(null)
                  if (!started || !down) return
                  const box = regionBox(page, started.from, point(event))
                  if (box) onSelectRegion(box)
                }
              : undefined
          }
          className={`group relative ${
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
          {expandable ? (
            <div className="sticky bottom-4 z-10 -mt-12 flex justify-end pr-3 pb-2 pointer-events-none">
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
                /* Sticky to the bottom of the scan viewport: stays accessible while
                   scrolling without covering headers or contract titles at the top. */
                className="pointer-events-auto inline-flex min-h-9 items-center gap-1.5 rounded-control border border-rule bg-sheet px-2.5 py-1 text-caption text-ink shadow-pop transition-[opacity,color,background-color,transform] duration-150 ease-out-quick can-hover:text-ink-strong hoverable:opacity-0 hoverable:group-hover:opacity-100 hoverable:group-focus-within:opacity-100 active:scale-95 md:min-h-8"
                title="Развернуть скан на весь экран"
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
                <span>Развернуть</span>
              </button>
            </div>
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
                const underCursor = !drag && hovered?.id === block.block_id
                return (
                  <rect
                    key={block.block_id}
                    id={`block-${block.block_id}`}
                    ref={block.block_id === firstActive ? activeRef : undefined}
                    x={rect.x}
                    y={rect.y}
                    width={rect.width}
                    height={rect.height}
                    aria-label={block.text}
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
                    style={{ pointerEvents: 'all' }}
                    className={
                      drag ? undefined : onEditBlock ? 'cursor-pointer' : 'cursor-help'
                    }
                    onClick={
                      !drag && onEditBlock
                        ? (event) => {
                            event.stopPropagation()
                            clearHoverTimeout()
                            setHovered(null)
                            onEditBlock(block.block_id)
                          }
                        : undefined
                    }
                    onPointerEnter={() => {
                      if (dragRef.current) return
                      clearHoverTimeout()
                      setHovered({ id: block.block_id, type: block.type, rect })
                    }}
                    onPointerLeave={() => {
                      if (dragRef.current) return
                      scheduleClearHover()
                    }}
                    onMouseEnter={() => {
                      if (dragRef.current) return
                      clearHoverTimeout()
                      setHovered({ id: block.block_id, type: block.type, rect })
                    }}
                    onMouseLeave={() => {
                      if (dragRef.current) return
                      scheduleClearHover()
                    }}
                  />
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
          {hovered && onEditBlock && !drag ? (
            <div
              style={{
                left: `${Math.min(75, Math.max(2, hovered.rect.x * 100))}%`,
                top: `${Math.max(2, (hovered.rect.y - 0.045) * 100)}%`,
              }}
              className="pointer-events-auto absolute z-20 inline-flex items-center gap-1.5 rounded-control border border-rule bg-sheet px-2 py-0.5 text-micro text-ink shadow-pop transition-all animate-fade-in"
              onPointerDown={(event) => event.stopPropagation()}
              onPointerEnter={clearHoverTimeout}
              onPointerLeave={scheduleClearHover}
            >
              <span className="text-ink-soft">
                {BLOCK_TYPE_WORD[hovered.type] ?? hovered.type}
              </span>
              <span className="text-rule-strong" aria-hidden="true">
                ·
              </span>
              <button
                type="button"
                onClick={(event) => {
                  event.stopPropagation()
                  clearHoverTimeout()
                  setHovered(null)
                  onEditBlock(hovered.id)
                }}
                className="font-medium text-ink hoverable:can-hover:underline focus-visible:underline"
                title="Открыть блок в редакторе"
              >
                Правка ✎
              </button>
            </div>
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
