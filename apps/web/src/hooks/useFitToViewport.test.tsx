// @vitest-environment jsdom
import { render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useFitToViewport } from './useFitToViewport'

function List({ top }: { top: number }) {
  const ref = useRef<HTMLUListElement>(null)
  useFitToViewport(ref)
  return (
    <ul
      ref={(node) => {
        ref.current = node
        if (node) node.getBoundingClientRect = () => ({ top }) as DOMRect
      }}
      data-testid="list"
    />
  )
}

function media(matches: boolean) {
  vi.stubGlobal('matchMedia', () => ({
    matches,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
}

describe('useFitToViewport', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('caps the list at the window edge below where it stands now', () => {
    media(true)
    window.innerHeight = 960
    const { getByTestId } = render(<List top={380} />)
    // The queue started 380px down: 960 - 380 - 16, not the old «100dvh - 9rem» = 816.
    expect(getByTestId('list').style.maxHeight).toBe('564px')
  })

  it('leaves narrow layouts to the stylesheet', () => {
    media(false)
    const { getByTestId } = render(<List top={380} />)
    expect(getByTestId('list').style.maxHeight).toBe('')
  })
})
