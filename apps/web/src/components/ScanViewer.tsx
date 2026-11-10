import { useCallback, useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { createPortal } from 'react-dom'

import { trapTab } from '@/lib/dom'

import { CloseButton } from './ui'

type View = { scale: number; x: number; y: number }

const MIN_SCALE = 1
const MAX_SCALE = 8
/** Double tap lands here: enough to read a footnote, not enough to get lost. */
const TAP_SCALE = 2.5

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value))
}

/**
 * The scan at a size a person can actually read.
 *
 * A page raster is 950-2400px wide; fitted to a phone it is a thumbnail, and a thumbnail
 * cannot verify anything. The viewer shows the same image in an overlay where it zooms
 * under a pinch, a wheel or a double tap, and pans by dragging - the gestures every photo
 * viewer already taught the reader.
 */
export function ScanViewer({
  src,
  alt,
  caption,
  onClose,
}: {
  src: string
  alt: string
  caption?: string
  onClose: () => void
}) {
  const [view, setView] = useState<View>({ scale: 1, x: 0, y: 0 })
  const [gesture, setGesture] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  const imageRef = useRef<HTMLImageElement>(null)
  const pointers = useRef(new Map<number, { x: number; y: number }>())
  const pinch = useRef<{ distance: number; view: View } | null>(null)
  const dragged = useRef(false)

  /** Never let a zoomed page be dragged out of the window: pan stops at its edge. */
  const keepInside = useCallback((next: View): View => {
    const image = imageRef.current
    if (!image) return next
    const roomX = Math.max(0, (image.offsetWidth * next.scale - image.offsetWidth) / 2)
    const roomY = Math.max(0, (image.offsetHeight * next.scale - image.offsetHeight) / 2)
    return {
      scale: next.scale,
      x: clamp(next.x, -roomX, roomX),
      y: clamp(next.y, -roomY, roomY),
    }
  }, [])

  const zoomAt = useCallback(
    (clientX: number, clientY: number, factor: number) => {
      const box = boxRef.current
      if (!box) return
      const rect = box.getBoundingClientRect()
      const centreX = rect.left + rect.width / 2
      const centreY = rect.top + rect.height / 2
      setView((current) => {
        const scale = clamp(current.scale * factor, MIN_SCALE, MAX_SCALE)
        if (scale === current.scale) return current
        // The point under the fingers stays under the fingers.
        const px = clientX - centreX
        const py = clientY - centreY
        const ratio = scale / current.scale
        return keepInside({
          scale,
          x: px - (px - current.x) * ratio,
          y: py - (py - current.y) * ratio,
        })
      })
    },
    [keepInside],
  )

  const reset = useCallback(() => setView({ scale: 1, x: 0, y: 0 }), [])

  useEffect(() => {
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    // `autoFocus` on a div is a promise React does not keep: only form controls take focus
    // from it. A modal that never receives focus leaves the keyboard on the page behind it.
    rootRef.current?.focus({ preventScroll: true })
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
        return
      }
      // The scan covers the page behind it: Tab must not walk into the document under
      // the scrim while the reader is looking at the page on top of it.
      if (trapTab(event, rootRef.current)) return
      // Zooming with a pointer is easy; panning is not, for a reader without one. The
      // arrows move the page the same way a drag does, one step at a time.
      if (
        event.key === 'ArrowLeft' ||
        event.key === 'ArrowRight' ||
        event.key === 'ArrowUp' ||
        event.key === 'ArrowDown'
      ) {
        event.preventDefault()
        const step = event.shiftKey ? 80 : 24
        setView((current) =>
          current.scale <= MIN_SCALE
            ? current
            : keepInside({
                scale: current.scale,
                x:
                  current.x +
                  (event.key === 'ArrowLeft' ? step : event.key === 'ArrowRight' ? -step : 0),
                y:
                  current.y +
                  (event.key === 'ArrowUp' ? step : event.key === 'ArrowDown' ? -step : 0),
              }),
        )
        return
      }
      if (event.key === '+' || event.key === '=') {
        const box = boxRef.current?.getBoundingClientRect()
        if (box) zoomAt(box.left + box.width / 2, box.top + box.height / 2, 1.4)
      }
      if (event.key === '-') {
        const box = boxRef.current?.getBoundingClientRect()
        if (box) zoomAt(box.left + box.width / 2, box.top + box.height / 2, 1 / 1.4)
      }
      if (event.code === 'Digit0') reset()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.body.style.overflow = previous
      document.removeEventListener('keydown', onKey)
    }
  }, [onClose, reset, zoomAt, keepInside])

  useEffect(() => {
    const box = boxRef.current
    if (!box) return

    function onWheel(event: WheelEvent) {
      event.preventDefault()
      // Pinch on Mac trackpad sends wheel events with ctrlKey: true
      if (event.ctrlKey) {
        const factor = Math.exp(-event.deltaY * 0.015)
        zoomAt(event.clientX, event.clientY, factor)
      } else {
        const factor = Math.exp(-event.deltaY / 250)
        zoomAt(event.clientX, event.clientY, factor)
      }
    }

    function onGestureStart(event: Event) {
      event.preventDefault()
    }

    function onGestureChange(event: Event) {
      event.preventDefault()
      const gestureEv = event as unknown as { clientX: number; clientY: number; scale: number }
      if (typeof gestureEv.scale === 'number') {
        zoomAt(gestureEv.clientX, gestureEv.clientY, gestureEv.scale)
      }
    }

    box.addEventListener('wheel', onWheel, { passive: false })
    box.addEventListener('gesturestart', onGestureStart, { passive: false })
    box.addEventListener('gesturechange', onGestureChange, { passive: false })

    return () => {
      box.removeEventListener('wheel', onWheel)
      box.removeEventListener('gesturestart', onGestureStart)
      box.removeEventListener('gesturechange', onGestureChange)
    }
  }, [zoomAt])

  function distanceOf() {
    const [a, b] = [...pointers.current.values()]
    if (!a || !b) return 0
    return Math.hypot(a.x - b.x, a.y - b.y)
  }

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0 && event.pointerType === 'mouse') return
    dragged.current = false
    setGesture(true)
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
    event.currentTarget.setPointerCapture(event.pointerId)
    if (pointers.current.size === 2) {
      pinch.current = { distance: distanceOf(), view }
    }
  }

  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    const previous = pointers.current.get(event.pointerId)
    if (!previous) return
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })

    if (pointers.current.size === 1) {
      const dx = event.clientX - previous.x
      const dy = event.clientY - previous.y
      if (Math.hypot(dx, dy) > 5) dragged.current = true
      setView((current) =>
        current.scale === 1
          ? current
          : keepInside({ scale: current.scale, x: current.x + dx, y: current.y + dy }),
      )
      return
    }

    const start = pinch.current
    if (pointers.current.size === 2 && start && start.distance > 0) {
      dragged.current = true
      const factor = distanceOf() / start.distance
      const scale = clamp(start.view.scale * factor, MIN_SCALE, MAX_SCALE)
      const box = boxRef.current?.getBoundingClientRect()
      const [a, b] = [...pointers.current.values()]
      if (!box || !a || !b) return
      const midX = (a.x + b.x) / 2 - (box.left + box.width / 2)
      const midY = (a.y + b.y) / 2 - (box.top + box.height / 2)
      const ratio = scale / start.view.scale
      setView(
        keepInside({
          scale,
          x: midX - (midX - start.view.x) * ratio,
          y: midY - (midY - start.view.y) * ratio,
        }),
      )
    }
  }

  function onPointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    pointers.current.delete(event.pointerId)
    if (pointers.current.size < 2) pinch.current = null
    if (pointers.current.size === 0) {
      setGesture(false)
      if (!dragged.current && view.scale <= MIN_SCALE) {
        zoomAt(event.clientX, event.clientY, TAP_SCALE)
      }
    }
  }

  return createPortal(
    <div
      ref={rootRef}
      role="dialog"
      aria-modal="true"
      aria-label="Просмотр скана"
      tabIndex={-1}
      className="fixed inset-0 z-50 flex flex-col bg-scrim print-hide outline-none" // design-allow: R6 ADR-0038
    >
      <div className="flex items-center justify-between gap-2 px-3 pb-1 pt-[calc(env(safe-area-inset-top)+0.5rem)] text-on-dark">
        <p className="min-w-0 truncate text-small" title={caption ?? alt}>
          {caption ?? alt}
        </p>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => {
              const box = boxRef.current?.getBoundingClientRect()
              if (box) zoomAt(box.left + box.width / 2, box.top + box.height / 2, 1 / 1.4)
            }}
            disabled={view.scale <= MIN_SCALE}
            aria-label="Уменьшить"
            className="flex size-11 items-center justify-center rounded-control text-title transition-colors enabled:can-hover:bg-lift disabled:opacity-40 md:size-9"
          >
            −
          </button>
          <button
            type="button"
            onClick={reset}
            aria-label="Сбросить масштаб"
            className="numeric min-h-11 min-w-14 rounded-control px-2 font-mono text-caption transition-colors can-hover:bg-lift md:min-h-9"
          >
            {Math.round(view.scale * 100)}%
          </button>
          <button
            type="button"
            onClick={() => {
              const box = boxRef.current?.getBoundingClientRect()
              if (box) zoomAt(box.left + box.width / 2, box.top + box.height / 2, 1.4)
            }}
            disabled={view.scale >= MAX_SCALE}
            aria-label="Увеличить"
            className="flex size-11 items-center justify-center rounded-control text-title transition-colors enabled:can-hover:bg-lift disabled:opacity-40 md:size-9"
          >
            +
          </button>
          <CloseButton
            label="Закрыть просмотр"
            onClick={onClose}
            className="text-on-dark can-hover:bg-lift can-hover:text-on-dark"
          />
        </div>
      </div>

      <div
        ref={boxRef}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onDoubleClick={(event) => {
          // A double click after a drag is the end of the drag, not a request to zoom.
          if (dragged.current) {
            dragged.current = false
            return
          }
          if (view.scale > MIN_SCALE) {
            reset()
            return
          }
          zoomAt(event.clientX, event.clientY, TAP_SCALE)
        }}
        className="relative flex min-h-0 flex-1 items-center justify-center overflow-hidden p-2 pb-[calc(env(safe-area-inset-bottom)+0.5rem)]"
        style={{ touchAction: 'none', cursor: view.scale > 1 ? 'grab' : 'zoom-in' }}
      >
        <img
          ref={imageRef}
          src={src}
          alt={alt}
          draggable={false}
          data-scan-image="true"
          className="max-h-full max-w-full select-none object-contain"
          style={{
            transform: `translate3d(${Math.round(view.x)}px, ${Math.round(view.y)}px, 0) scale(${view.scale})`,
            transformOrigin: 'center center',
            backfaceVisibility: 'hidden',
            willChange: 'transform',
            transition: gesture ? 'none' : 'transform 120ms ease-out',
          }}
        />
      </div>
    </div>,
    document.body,
  )
}
