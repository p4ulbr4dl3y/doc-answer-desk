// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useFitsAsGrid } from './useFitsAsGrid'

afterEach(() => {
  vi.restoreAllMocks()
})

/** jsdom lays nothing out: the grid's content width and the box's width are stubbed. */
function stub(scrollWidth: number, clientWidth: number) {
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(scrollWidth)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(clientWidth)
}

function Preview({ rows }: { rows: number }) {
  const ref = useRef<HTMLDivElement>(null)
  const fits = useFitsAsGrid(ref, rows)
  return (
    <div ref={ref} data-testid="box" data-fits={fits ? 'grid' : 'pairs'}>
      <div data-grid="" />
    </div>
  )
}

describe('useFitsAsGrid', () => {
  it('draws the grid for a table that fits its box', () => {
    stub(554, 554)
    render(<Preview rows={3} />)
    expect(screen.getByTestId('box').dataset.fits).toBe('grid')
  })

  it('turns to records for the same table in a narrower box', () => {
    // 322 px of table in a 304 px panel: the citation panel of ADR-0118.
    stub(322, 304)
    render(<Preview rows={3} />)
    expect(screen.getByTestId('box').dataset.fits).toBe('pairs')
  })

  it('measures again when the window is resized', async () => {
    stub(554, 554)
    render(<Preview rows={3} />)
    expect(screen.getByTestId('box').dataset.fits).toBe('grid')

    vi.restoreAllMocks()
    stub(322, 304)
    await vi.waitFor(() => {
      window.dispatchEvent(new Event('resize'))
      expect(screen.getByTestId('box').dataset.fits).toBe('pairs')
    })
  })

  it('goes back to the grid when the box widens again', async () => {
    // The grid is not in the document while records are drawn, so a widened window has
    // nothing to measure. The hook remembers the width the table needed, and the box alone
    // decides from then on — otherwise the preview would stay in records forever.
    stub(322, 304)
    render(<Preview rows={3} />)
    expect(screen.getByTestId('box').dataset.fits).toBe('pairs')

    vi.restoreAllMocks()
    stub(304, 554)
    await vi.waitFor(() => {
      window.dispatchEvent(new Event('resize'))
      expect(screen.getByTestId('box').dataset.fits).toBe('grid')
    })
  })

  it('forgets the remembered width when the table changes', async () => {
    // A table that needed 322 px says nothing about the next one: a narrow table in a wide
    // box must be a grid even though the previous one was not.
    stub(322, 304)
    const { rerender } = render(<Preview rows={3} />)
    expect(screen.getByTestId('box').dataset.fits).toBe('pairs')

    stub(118, 304)
    rerender(<Preview rows={5} />)
    await vi.waitFor(() => {
      expect(screen.getByTestId('box').dataset.fits).toBe('grid')
    })
  })
})
