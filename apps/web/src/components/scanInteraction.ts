import type { FractionRect } from '@/lib/bbox'
import { ApiError, describeError } from '@/lib/errors'

/**
 * Take the pointer even when it leaves the scan.
 *
 * jsdom has no pointer capture, and the drag is geometry that `lib/region` proves on its
 * own, so a test may render this surface without a browser holding the pointer.
 */
export function capturePointer(target: Element, pointerId: number) {
  const element = target as Element & { setPointerCapture?: (id: number) => void }
  try {
    element.setPointerCapture?.(pointerId)
  } catch {
    // The browser refuses to capture a pointer it does not know (a synthetic event, a
    // pointer already released). The drag still tracks inside the scan, which is where a
    // person draws anyway, so there is nothing to repair and nothing to say.
  }
}

export function regionErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 400)
      return 'Область слишком мелкая или целиком вне страницы. Выделите её заново.'
    if (error.code === 'PermanentError')
      return 'Движок не смог прочитать эту область. Попробуйте выделить её уже.'
  }
  return describeError(error)
}

/** Where the pointer is on the raster, as a fraction of the page. */
export function point(event: React.PointerEvent<HTMLElement>): FractionRect {
  const rect = event.currentTarget.getBoundingClientRect()
  const clamp = (value: number) => Math.min(1, Math.max(0, value))
  return {
    x: rect.width > 0 ? clamp((event.clientX - rect.left) / rect.width) : 0,
    y: rect.height > 0 ? clamp((event.clientY - rect.top) / rect.height) : 0,
    width: 0,
    height: 0,
  }
}

export function boxBetween(a: FractionRect, b: FractionRect): FractionRect {
  const x = Math.min(a.x, b.x)
  const y = Math.min(a.y, b.y)
  return { x, y, width: Math.abs(a.x - b.x), height: Math.abs(a.y - b.y) }
}
