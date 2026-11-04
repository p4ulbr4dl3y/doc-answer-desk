// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import { trapTab } from './dom'

function box(): HTMLElement {
  const surface = document.createElement('div')
  surface.innerHTML =
    '<button type="button">первый</button><input /><button type="button">последний</button>'
  document.body.append(surface)
  return surface
}

function tab(shiftKey = false): KeyboardEvent {
  return new KeyboardEvent('keydown', { key: 'Tab', shiftKey, cancelable: true, bubbles: true })
}

afterEach(() => {
  document.body.replaceChildren()
})

describe('trapTab', () => {
  it('leaves every other key alone', () => {
    const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true })
    expect(trapTab(event, box())).toBe(false)
    expect(event.defaultPrevented).toBe(false)
  })

  it('does nothing without a surface', () => {
    expect(trapTab(tab(), null)).toBe(false)
  })

  it('wraps Tab from the last control to the first', () => {
    const surface = box()
    const last = surface.querySelectorAll('button')[1] as HTMLElement
    last.focus()
    const event = tab()

    expect(trapTab(event, surface)).toBe(true)
    expect(event.defaultPrevented).toBe(true)
    expect(surface.querySelector('button')).toHaveFocus()
  })

  it('wraps Shift+Tab from the first control to the last', () => {
    const surface = box()
    const first = surface.querySelector('button') as HTMLElement
    first.focus()
    const event = tab(true)

    expect(trapTab(event, surface)).toBe(true)
    expect(surface.querySelectorAll('button')[1]).toHaveFocus()
  })

  it('pulls focus into the surface when it has wandered outside', () => {
    const surface = box()
    const outside = document.createElement('button')
    document.body.append(outside)
    outside.focus()
    const event = tab()

    expect(trapTab(event, surface)).toBe(true)
    expect(surface.querySelector('button')).toHaveFocus()
  })

  it('lets Tab move normally between controls inside the surface', () => {
    const surface = box()
    const first = surface.querySelector('button') as HTMLElement
    first.focus()
    const event = tab()

    expect(trapTab(event, surface)).toBe(false)
    expect(event.defaultPrevented).toBe(false)
  })
})
