// @vitest-environment jsdom
import { fireEvent, render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useScrollEdges } from './useScrollEdges'

function Box({ enabled = true }: { enabled?: boolean }) {
  const ref = useRef<HTMLDivElement | null>(null)
  const edges = useScrollEdges(ref, undefined, enabled)
  return <div ref={ref} data-left={String(edges.left)} data-right={String(edges.right)} />
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useScrollEdges', () => {
  it('tracks left and right overflow across scroll positions', () => {
    let scrollLeft = 0
    vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(300)
    vi.spyOn(HTMLElement.prototype, 'scrollLeft', 'get').mockImplementation(() => scrollLeft)
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      cb(0)
      return 1
    })

    const { container } = render(<Box />)
    const node = container.firstElementChild as HTMLDivElement
    expect(node).toHaveAttribute('data-left', 'false')
    expect(node).toHaveAttribute('data-right', 'true')

    scrollLeft = 100
    fireEvent.scroll(node)
    expect(node).toHaveAttribute('data-left', 'true')
    expect(node).toHaveAttribute('data-right', 'true')

    scrollLeft = 300
    fireEvent.scroll(node)
    expect(node).toHaveAttribute('data-left', 'true')
    expect(node).toHaveAttribute('data-right', 'false')
  })

  it('clears both edges when disabled or fitting', () => {
    vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(300)
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(300)

    const { container } = render(<Box enabled />)
    const node = container.firstElementChild as HTMLDivElement
    expect(node).toHaveAttribute('data-left', 'false')
    expect(node).toHaveAttribute('data-right', 'false')
  })
})
