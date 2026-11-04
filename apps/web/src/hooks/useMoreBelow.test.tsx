// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useMoreBelow } from './useMoreBelow'

afterEach(() => {
  vi.restoreAllMocks()
})

/** A box that overflows, as jsdom reports every box: the sizes are stubbed, not laid out. */
function stubOverflow(scrollHeight: number, clientHeight: number) {
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(scrollHeight)
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(clientHeight)
}

function Box() {
  const ref = useRef<HTMLDivElement>(null)
  const more = useMoreBelow(ref)
  return <div ref={ref} data-testid="box" data-more={more ? 'yes' : 'no'} />
}

describe('useMoreBelow', () => {
  it('reports a box that hides something the first time it is measured', () => {
    stubOverflow(800, 400)
    render(<Box />)
    expect(screen.getByTestId('box').dataset.more).toBe('yes')
  })

  it('reports nothing for a box whose content fits', () => {
    stubOverflow(400, 400)
    render(<Box />)
    expect(screen.getByTestId('box').dataset.more).toBe('no')
  })
})
