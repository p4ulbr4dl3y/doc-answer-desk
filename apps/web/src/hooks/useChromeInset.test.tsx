// @vitest-environment jsdom
import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useChromeInset } from './useChromeInset'

function Probe() {
  const inset = useChromeInset()
  return <output data-testid="inset">{inset}</output>
}

function rectOf(top: number, bottom: number): DOMRect {
  return {
    x: 0,
    y: top,
    width: 100,
    height: bottom - top,
    top,
    right: 100,
    bottom,
    left: 0,
    toJSON: () => ({}),
  } as DOMRect
}

describe('useChromeInset', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('picks up sticky chrome that mounts after the first measure', async () => {
    const rects = new Map<string, { top: number; bottom: number }>([
      ['masthead', { top: 0, bottom: 57 }],
    ])
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(
      function (this: Element) {
        const key = this.getAttribute('data-testid') ?? 'other'
        const rect = rects.get(key) ?? { top: 0, bottom: 0 }
        return rectOf(rect.top, rect.bottom)
      },
    )
    const { container } = render(
      <>
        <header data-testid="masthead" style={{ position: 'sticky', top: 0 }}>
          шапка
        </header>
        <Probe />
      </>,
    )
    expect(screen.getByTestId('inset').textContent).toBe('57')

    // The toolbar mounts once the document loads, after the hook measured alone.
    await act(async () => {
      const toolbar = document.createElement('div')
      toolbar.setAttribute('data-testid', 'toolbar')
      toolbar.setAttribute('data-sticky-chrome', 'true')
      toolbar.style.position = 'sticky'
      rects.set('toolbar', { top: 56, bottom: 104 })
      container.appendChild(toolbar)
      await new Promise((resolve) => setTimeout(resolve, 50))
    })
    expect(screen.getByTestId('inset').textContent).toBe('104')
  })
})
