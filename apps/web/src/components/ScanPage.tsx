import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { bboxFraction, type FractionRect } from '@/lib/bbox'
import { useBlobUrl } from '@/hooks/useBlobUrl'
import { ApiError, describeError } from '@/lib/errors'
import { pageLabel } from '@/lib/format'
import { BLOCK_TYPE_WORD, BLOCK_TYPES } from '@/lib/corrections'
import { regionBox, type RegionBox } from '@/lib/region'

import { ScanViewer } from './ScanViewer'
import { Badge, Button, CloseButton, ErrorNotice, Spinner } from './ui'
import { Select } from './select'
import { ConfirmInline } from './ConfirmInline'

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

function regionErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 400)
      return 'Область слишком мелкая или целиком вне страницы. Выделите её заново.'
    if (error.code === 'PermanentError')
      return 'Движок не смог прочитать эту область. Попробуйте выделить её уже.'
  }
  return describeError(error)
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
  regionBusy = false,
  regionError = null,
  regionTexts = [],
  onSelectRegion,
  onSaveBlock,
  onDeleteBlock,
  onAddRegionBlock,
  onInsertRegion,
  onDismissRegion,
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
  regionBusy?: boolean
  regionError?: unknown
  regionTexts?: readonly string[]
  /** Offered only where a page can be corrected: reading a region exists to fix a page. */
  onSelectRegion?: (box: RegionBox) => void
  /** Save an inline correction of a single block. */
  onSaveBlock?: (blockId: string, text: string, type: string) => Promise<boolean>
  /** Delete a single block inline. */
  onDeleteBlock?: (blockId: string) => Promise<boolean>
  /** Save a newly recognized region directly to the page layout. */
  onAddRegionBlock?: (text: string, type: string, box: RegionBox) => Promise<boolean>
  /** Hand recognized lines to full page editor. */
  onInsertRegion?: () => void
  /** Dismiss the current region selection. */
  onDismissRegion?: () => void
}) {
  const image = usePageImage(documentId, page.index)
  const url = useBlobUrl(image.data)
  const [hovered, setHovered] = useState<{ id: string; text: string; type: string } | null>(null)
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null)
  const [pinned, setPinned] = useState<{
    id: string
    text: string
    type: string
    rect: FractionRect
  } | null>(null)
  const [pinnedText, setPinnedText] = useState('')
  const [pinnedType, setPinnedType] = useState('')
  const [pinnedSaving, setPinnedSaving] = useState(false)
  const [pinnedDeleting, setPinnedDeleting] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [regionDraftText, setRegionDraftText] = useState('')
  const [regionDraftType, setRegionDraftType] = useState('text')
  const [regionSaving, setRegionSaving] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const pinnedRef = useRef<HTMLDivElement | null>(null)
  const regionRef = useRef<HTMLDivElement | null>(null)
  const [expanded, setExpanded] = useState(false)
  /** Tracks whether the pointer moved enough during pointerdown to count as a drag, so following click event is ignored. */
  const didDragRef = useRef(false)
  /** The drag in progress, in page fractions; `null` between drags. */
  const [drag, setDrag] = useState<{ from: FractionRect; to: FractionRect } | null>(null)
  /* The same drag in a ref: pointer events of one gesture can arrive before React has
     re-rendered, and reading the drag from state would then be reading `null`. */
  const dragRef = useRef<{ from: FractionRect; to: FractionRect } | null>(null)
  const expandRef = useRef<HTMLButtonElement | null>(null)

  const windowWidth = typeof window !== 'undefined' ? window.innerWidth : 1024
  const windowHeight = typeof window !== 'undefined' ? window.innerHeight : 768
  const isRight = cursor ? cursor.x > windowWidth * 0.65 : false
  const isBottom = cursor ? cursor.y > windowHeight * 0.7 : false

  useEffect(() => {
    if (!pinned) {
      setConfirmDelete(false)
      return
    }
    setConfirmDelete(false)
    const frame = requestAnimationFrame(() => {
      pinnedRef.current?.scrollIntoView({ block: 'nearest' })
      textareaRef.current?.focus()
      textareaRef.current?.select()
    })
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        setPinned(null)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [pinned])

  useEffect(() => {
    if (region) {
      setRegionDraftText(regionTexts && regionTexts.length > 0 ? regionTexts.join('\n') : '')
      setRegionDraftType('text')
      const frame = requestAnimationFrame(() => {
        regionRef.current?.scrollIntoView({ block: 'nearest' })
      })
      return () => cancelAnimationFrame(frame)
    }
  }, [region, regionTexts])

  useEffect(() => {
    if (!region) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        onDismissRegion?.()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [region, onDismissRegion])

  const typeOptions = useMemo(() => {
    const word = (type: string) => BLOCK_TYPE_WORD[type] ?? type
    const known = BLOCK_TYPES.map((type) => ({ value: type, label: word(type) }))
    if (pinned && !(BLOCK_TYPES as readonly string[]).includes(pinned.type)) {
      return [...known, { value: pinned.type, label: word(pinned.type) }]
    }
    return known
  }, [pinned])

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
          onClick={() => {
            if (drag || didDragRef.current) return
            if (pinned) {
              setPinned(null)
              return
            }
            if (region && onDismissRegion) {
              onDismissRegion()
              return
            }
            if (expandable && !onSelectRegion) setExpanded(true)
          }}
          data-region-select={onSelectRegion ? 'true' : undefined}
          onPointerDown={
            onSelectRegion
              ? (event) => {
                  didDragRef.current = false
                  const at = point(event)
                  dragRef.current = { from: at, to: at }
                }
              : undefined
          }
          onPointerMove={
            onSelectRegion
              ? (event) => {
                  if (!dragRef.current) return
                  const at = point(event)
                  const moved =
                    Math.abs(dragRef.current.from.x - at.x) > 0.01 ||
                    Math.abs(dragRef.current.from.y - at.y) > 0.01
                  if (moved) {
                    if (!didDragRef.current) {
                      capturePointer(event.currentTarget, event.pointerId)
                      setHovered(null)
                      setCursor(null)
                      setPinned(null)
                      if (region && onDismissRegion) onDismissRegion()
                    }
                    didDragRef.current = true
                    dragRef.current = { from: dragRef.current.from, to: at }
                    setDrag(dragRef.current)
                  }
                }
              : undefined
          }
          onPointerUp={
            onSelectRegion
              ? (event) => {
                  const started = dragRef.current
                  dragRef.current = null
                  setDrag(null)
                  if (didDragRef.current) {
                    setTimeout(() => {
                      didDragRef.current = false
                    }, 100)
                    if (started) {
                      const box = regionBox(page, started.from, point(event))
                      if (box) onSelectRegion(box)
                    }
                  }
                  setHovered(null)
                  setCursor(null)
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
                const isPinned = pinned?.id === block.block_id
                // A stale hover survives the switch into selecting (the pointer is still
                // over the same line), so the guard is on the mode, not on the state.
                const underCursor = !drag && (hovered?.id === block.block_id || isPinned)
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
                      highlighted || isPinned
                        ? 'var(--color-scan-active)'
                        : underCursor
                          ? 'var(--color-scan-hover)'
                          : 'transparent'
                    }
                    stroke={
                      highlighted || isPinned
                        ? 'var(--color-scan-edge)'
                        : underCursor
                          ? 'var(--color-scan-hint)'
                          : 'transparent'
                    }
                    strokeWidth={highlighted || isPinned ? 2 : 1}
                    vectorEffect="non-scaling-stroke"
                    style={{ pointerEvents: 'all' }}
                    className={drag ? undefined : 'cursor-pointer'}
                    onClick={(event) => {
                      if (drag || didDragRef.current) return
                      event.stopPropagation()
                      setHovered(null)
                      setCursor(null)
                      setPinned({
                        id: block.block_id,
                        text: block.text,
                        type: block.type,
                        rect,
                      })
                      setPinnedText(block.text)
                      setPinnedType(block.type)
                    }}
                    /* When drawing a region or when popover is open, tooltips stay out of the way. */
                    onPointerEnter={(event) => {
                      if (drag || pinned || region) return
                      setHovered({ id: block.block_id, text: block.text, type: block.type })
                      setCursor({ x: event.clientX, y: event.clientY })
                    }}
                    onPointerMove={(event) => {
                      if (drag || pinned || region) return
                      setCursor({ x: event.clientX, y: event.clientY })
                    }}
                    onPointerLeave={() => {
                      setHovered(null)
                      setCursor(null)
                    }}
                    onMouseEnter={(event) => {
                      if (drag || pinned || region) return
                      setHovered({ id: block.block_id, text: block.text, type: block.type })
                      setCursor({ x: event.clientX, y: event.clientY })
                    }}
                    onMouseMove={(event) => {
                      if (drag || pinned || region) return
                      setCursor({ x: event.clientX, y: event.clientY })
                    }}
                    onMouseLeave={() => {
                      setHovered(null)
                      setCursor(null)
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
          {pinned ? (
            <div
              ref={pinnedRef}
              data-pinned-block-popover="true"
              onClick={(event) => event.stopPropagation()}
              onPointerDown={(event) => event.stopPropagation()}
              style={{
                left: `${Math.min(62, Math.max(2, pinned.rect.x * 100))}%`,
                top: `${
                  pinned.rect.y > 0.62
                    ? Math.max(2, (pinned.rect.y - 0.28) * 100)
                    : Math.min(84, (pinned.rect.y + pinned.rect.height) * 100 + 1)
                }%`,
              }}
              className="absolute z-30 w-80 max-w-[calc(100%-1rem)] rounded-panel border border-rule-strong bg-sheet p-3 text-ink shadow-pop transition-all animate-fade-in"
            >
              <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-2">
                {onSaveBlock ? (
                  <Select
                    value={pinnedType}
                    options={typeOptions}
                    onChange={setPinnedType}
                    label="Тип блока"
                    className="w-36 shrink-0"
                  />
                ) : (
                  <Badge tone="neutral">{BLOCK_TYPE_WORD[pinned.type] ?? pinned.type}</Badge>
                )}
                <CloseButton label="Закрыть" onClick={() => setPinned(null)} />
              </div>

              {onSaveBlock ? (
                <form
                  onSubmit={async (event) => {
                    event.preventDefault()
                    if (pinnedSaving || pinnedDeleting) return
                    setPinnedSaving(true)
                    try {
                      const ok = await onSaveBlock(pinned.id, pinnedText, pinnedType)
                      if (ok) setPinned(null)
                    } finally {
                      setPinnedSaving(false)
                    }
                  }}
                  className="space-y-2"
                >
                  <textarea
                    ref={textareaRef}
                    value={pinnedText}
                    onChange={(event) => setPinnedText(event.target.value)}
                    rows={3}
                    aria-label="Текст блока"
                    className="field field-sizing-content max-h-48 min-h-14 resize-y font-serif text-small py-1.5"
                    placeholder="Текст блока..."
                  />
                  {confirmDelete ? (
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-rule pt-2">
                      <span className="text-caption text-rust">Удалить блок?</span>
                      <ConfirmInline
                        actionLabel="Удалить"
                        busyLabel="Удаление…"
                        busy={pinnedDeleting}
                        onCancel={() => setConfirmDelete(false)}
                        onConfirm={async () => {
                          if (!onDeleteBlock || pinnedDeleting) return
                          setPinnedDeleting(true)
                          try {
                            const ok = await onDeleteBlock(pinned.id)
                            if (ok) setPinned(null)
                          } finally {
                            setPinnedDeleting(false)
                          }
                        }}
                      />
                    </div>
                  ) : (
                    <div className="flex items-center justify-between gap-2 pt-1">
                      {onDeleteBlock ? (
                        <Button
                          type="button"
                          variant="quietDanger"
                          size="sm"
                          disabled={pinnedSaving}
                          onClick={() => setConfirmDelete(true)}
                        >
                          Удалить
                        </Button>
                      ) : (
                        <span />
                      )}
                      <div className="flex items-center gap-2">
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          onClick={() => setPinned(null)}
                        >
                          Отмена
                        </Button>
                        <Button
                          type="submit"
                          variant="primary"
                          size="sm"
                          disabled={
                            pinnedSaving ||
                            pinnedDeleting ||
                            (pinnedText === pinned.text && pinnedType === pinned.type)
                          }
                        >
                          {pinnedSaving ? 'Сохранение…' : 'Сохранить'}
                        </Button>
                      </div>
                    </div>
                  )}
                </form>
              ) : (
                <div className="space-y-2">
                  <p className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-small text-ink select-text">
                    {pinned.text}
                  </p>
                  <div className="flex justify-end pt-1">
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => setPinned(null)}
                    >
                      Закрыть
                    </Button>
                  </div>
                </div>
              )}
            </div>
          ) : null}
          {selected && region && !drag ? (
            <div
              ref={regionRef}
              data-region-popover="true"
              onClick={(event) => event.stopPropagation()}
              onPointerDown={(event) => event.stopPropagation()}
              style={{
                left: `${Math.min(62, Math.max(2, selected.x * 100))}%`,
                top: `${
                  selected.y > 0.62
                    ? Math.max(2, (selected.y - 0.28) * 100)
                    : Math.min(84, (selected.y + selected.height) * 100 + 1)
                }%`,
              }}
              className="absolute z-30 w-80 max-w-[calc(100%-1rem)] rounded-panel border border-rule-strong bg-sheet p-3 text-ink shadow-pop transition-all animate-fade-in"
            >
              <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-2">
                {regionBusy ? (
                  <span className="text-caption font-medium text-ink-soft">Читаю область…</span>
                ) : regionError ? (
                  <span className="text-caption font-medium text-rust">Область не прочитана</span>
                ) : (
                  <Select
                    value={regionDraftType}
                    options={typeOptions}
                    onChange={setRegionDraftType}
                    label="Тип блока"
                    className="w-36 shrink-0"
                  />
                )}
                {onDismissRegion ? (
                  <CloseButton label="Закрыть" onClick={onDismissRegion} />
                ) : null}
              </div>

              {regionBusy ? (
                <div className="flex flex-col items-center justify-center gap-2 py-4">
                  <Spinner label="Читаю область…" />
                  <p className="text-caption text-ink-soft">Читаю область…</p>
                </div>
              ) : regionError ? (
                <div className="space-y-3 py-1">
                  <p className="text-small text-rust">{regionErrorMessage(regionError)}</p>
                  <div className="flex justify-end">
                    <Button variant="secondary" size="sm" onClick={onDismissRegion}>
                      Закрыть
                    </Button>
                  </div>
                </div>
              ) : (
                <form
                  onSubmit={async (event) => {
                    event.preventDefault()
                    if (regionSaving || !onAddRegionBlock) return
                    setRegionSaving(true)
                    try {
                      const ok = await onAddRegionBlock(
                        regionDraftText,
                        regionDraftType,
                        region,
                      )
                      if (ok && onDismissRegion) onDismissRegion()
                    } finally {
                      setRegionSaving(false)
                    }
                  }}
                  className="space-y-2"
                >
                  <textarea
                    value={regionDraftText}
                    onChange={(event) => setRegionDraftText(event.target.value)}
                    rows={3}
                    aria-label="Текст блока"
                    className="field field-sizing-content max-h-48 min-h-14 resize-y font-serif text-small py-1.5"
                    placeholder="Текст блока..."
                  />
                  {!regionDraftText.trim() ? (
                    <p className="text-caption text-ink-faint">
                      Движок не увидел текст. Вы можете ввести его вручную.
                    </p>
                  ) : null}
                  <div className="flex items-center justify-between gap-2 pt-1">
                    {onDismissRegion ? (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={onDismissRegion}
                      >
                        Отмена
                      </Button>
                    ) : (
                      <span />
                    )}
                    <div className="flex items-center gap-2">
                      {onInsertRegion ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={onInsertRegion}
                          title="Открыть в полном редакторе страницы"
                        >
                          В редактор
                        </Button>
                      ) : null}
                      {onAddRegionBlock ? (
                        <Button
                          type="submit"
                          variant="primary"
                          size="sm"
                          disabled={regionSaving || !regionDraftText.trim()}
                        >
                          {regionSaving ? 'Сохранение…' : 'Добавить блок'}
                        </Button>
                      ) : null}
                    </div>
                  </div>
                </form>
              )}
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

      {hovered && cursor && !pinned && !region && !drag && hovered.text.trim().length > 0 && typeof document !== 'undefined'
        ? createPortal(
            <div
              role="tooltip"
              data-block-tooltip="true"
              className="pointer-events-none fixed z-50 max-w-sm rounded-control border border-rule-strong bg-sheet p-2.5 text-caption text-ink shadow-pop transition-opacity duration-75 animate-fade-in"
              style={{
                left: isRight ? undefined : `${cursor.x + 14}px`,
                right: isRight ? `${windowWidth - cursor.x + 14}px` : undefined,
                top: isBottom ? undefined : `${cursor.y + 14}px`,
                bottom: isBottom ? `${windowHeight - cursor.y + 14}px` : undefined,
              }}
            >
              <div className="mb-1.5 flex items-center justify-between gap-2 border-b border-rule pb-1">
                <Badge tone="neutral">{BLOCK_TYPE_WORD[hovered.type] ?? hovered.type}</Badge>
              </div>
              <p className="whitespace-pre-wrap break-words leading-5">{hovered.text}</p>
            </div>,
            document.body,
          )
        : null}
    </div>
  )
}
