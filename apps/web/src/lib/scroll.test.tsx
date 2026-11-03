// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { moreBelow, revealInBox, useMoreBelow } from './scroll'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('moreBelow', () => {
  it('says nothing about a box that fits its content', () => {
    expect(moreBelow({ scrollTop: 0, clientHeight: 400, scrollHeight: 400 })).toBe(false)
  })

  it('forgives the rounding of a fractional device pixel ratio', () => {
    // A box that fits exactly can measure 401 against 400 and must not claim to be cut.
    expect(moreBelow({ scrollTop: 0, clientHeight: 400, scrollHeight: 401 })).toBe(false)
  })

  it('sees text under the bottom edge', () => {
    expect(moreBelow({ scrollTop: 0, clientHeight: 400, scrollHeight: 800 })).toBe(true)
  })

  it('stops saying it once the reader has reached the end', () => {
    expect(moreBelow({ scrollTop: 400, clientHeight: 400, scrollHeight: 800 })).toBe(false)
  })

  it('says it again when the reader scrolls back up', () => {
    expect(moreBelow({ scrollTop: 100, clientHeight: 400, scrollHeight: 800 })).toBe(true)
  })
})

describe('revealInBox', () => {
  const box = { top: 100, bottom: 400 }

  it('leaves a row that is already visible alone', () => {
    expect(revealInBox(box, { top: 200, bottom: 230 }, 0)).toBe(0)
  })

  it('scrolls just far enough to show a row under the bottom edge', () => {
    // 40px of the row is under the edge; the extra 4 is the margin that keeps it off it.
    expect(revealInBox(box, { top: 380, bottom: 420 }, 0)).toBe(24)
  })

  it('scrolls back for a row above the top edge, in the negative direction', () => {
    expect(revealInBox(box, { top: 80, bottom: 110 }, 200)).toBe(176)
  })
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
