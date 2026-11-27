import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/errors'
import { boxBetween, capturePointer, point, regionErrorMessage } from './scanInteraction'

function pointer(x: number, y: number, width = 100, height = 200) {
  return {
    clientX: x,
    clientY: y,
    currentTarget: { getBoundingClientRect: () => ({ left: 10, top: 20, width, height }) },
  } as unknown as React.PointerEvent<HTMLElement>
}

describe('scan interaction', () => {
  it('clamps coordinates to the raster and handles zero-size boxes', () => {
    expect(point(pointer(60, 120))).toEqual({ x: 0.5, y: 0.5, width: 0, height: 0 })
    expect(point(pointer(-5, 500))).toEqual({ x: 0, y: 1, width: 0, height: 0 })
    expect(point(pointer(60, 120, 0, 0))).toEqual({ x: 0, y: 0, width: 0, height: 0 })
  })

  it('normalizes a reverse drag', () => {
    const a = { x: 0.8, y: 0.6, width: 0, height: 0 }
    const b = { x: 0.3, y: 0.2, width: 0, height: 0 }
    expect(boxBetween(a, b)).toEqual({ x: 0.3, y: 0.2, width: 0.5, height: 0.39999999999999997 })
  })

  it('captures a pointer when supported and tolerates a rejected capture', () => {
    const capture = vi.fn()
    capturePointer({ setPointerCapture: capture } as unknown as Element, 7)
    expect(capture).toHaveBeenCalledWith(7)
    expect(() => capturePointer({} as Element, 7)).not.toThrow()
    expect(() =>
      capturePointer(
        {
          setPointerCapture: () => {
            throw Error('released')
          },
        } as unknown as Element,
        7,
      ),
    ).not.toThrow()
  })

  it('explains region validation and permanent errors', () => {
    expect(regionErrorMessage(new ApiError('bad', { status: 400, code: 'bad' }))).toContain(
      'слишком мелкая',
    )
    expect(
      regionErrorMessage(new ApiError('bad', { status: 500, code: 'PermanentError' })),
    ).toContain('не смог прочитать')
    expect(regionErrorMessage(new Error('network'))).toBe(
      'Не удалось выполнить действие. Попробуйте ещё раз.',
    )
  })
})
