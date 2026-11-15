// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { roomAt } from './composerPlacement'

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.replaceChildren()
})

function stubForm(top: number, bottom: number, windowHeight: number, lg: boolean) {
  Object.defineProperty(window, 'innerHeight', { value: windowHeight, configurable: true })
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: query.includes('64rem') ? lg : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  )
  const form = document.createElement('form')
  const trigger = document.createElement('button')
  form.append(trigger)
  document.body.append(form)
  form.getBoundingClientRect = () =>
    ({ top, bottom, left: 0, right: 400, width: 400, height: bottom - top }) as DOMRect
  return trigger
}

describe('roomAt', () => {
  it('uses coverOwnCard (side=over) when tall card sits in a cramped lg+ viewport', () => {
    const trigger = stubForm(195, 585, 502, true)
    expect(roomAt(trigger)).toEqual({ side: 'over', size: 416 })
  })

  it('skips coverOwnCard below lg so inline composer picker never collapses to side=over', () => {
    const trigger = stubForm(195, 585, 502, false)
    expect(roomAt(trigger)).toEqual({ side: 'up', size: 179 })
  })
})
