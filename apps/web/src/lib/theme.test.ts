// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'

import {
  SCAN_TONE_KEY,
  THEME_KEY,
  defaultTone,
  setScanTone,
  setTheme,
  systemIsDark,
  themePreference,
  parseTheme,
  parseTone,
  resolveTheme,
  resolveTone,
  THEME_LABELS,
  TONE_LABELS,
} from '@/lib/theme'

describe('resolveTheme', () => {
  it('follows the room while the reader has not chosen', () => {
    expect(resolveTheme('system', true)).toBe('dark')
    expect(resolveTheme('system', false)).toBe('light')
  })

  it('lets a hand on the switch win over the operating system', () => {
    expect(resolveTheme('light', true)).toBe('light')
    expect(resolveTheme('dark', false)).toBe('dark')
  })
})

describe('scan tone', () => {
  it('lights a page by the room until the reader reaches for the lamp', () => {
    expect(defaultTone('light')).toBe('paper')
    expect(defaultTone('dark')).toBe('lamp')
  })

  it('keeps a pinned tone when the room changes', () => {
    expect(resolveTone('paper', 'dark')).toBe('paper')
    expect(resolveTone('lamp', 'light')).toBe('lamp')
  })

  it('never offers a negative: a document is not a photograph', () => {
    expect(Object.keys(TONE_LABELS)).toEqual(['paper', 'lamp'])
    expect(Object.keys(THEME_LABELS)).toEqual(['light', 'dark', 'system'])
  })
})

describe('stored preferences', () => {
  it('treats junk as "not chosen" instead of blanking the screen', () => {
    expect(parseTheme('blue')).toBe('system')
    expect(parseTheme('')).toBe('system')
    expect(parseTheme(null)).toBe('system')
    expect(parseTone('negative')).toBeNull()
    expect(parseTone(undefined)).toBeNull()
  })

  it('reads back what it stores', () => {
    expect(parseTheme('dark')).toBe('dark')
    expect(parseTone('lamp')).toBe('lamp')
  })
})

describe('the document element carries the decision', () => {
  it('writes the theme where CSS and the browser chrome read it', () => {
    setTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(document.documentElement.style.colorScheme).toBe('dark')
    expect(window.localStorage.getItem(THEME_KEY)).toBe('dark')
    expect(themePreference()).toBe('dark')
  })

  it('lights a page by the room until the reader pins a tone', () => {
    setTheme('dark')
    setScanTone(null)
    expect(document.documentElement.dataset.scanTone).toBe('lamp')
    expect(window.localStorage.getItem(SCAN_TONE_KEY)).toBeNull()

    setScanTone('paper')
    expect(document.documentElement.dataset.scanTone).toBe('paper')
    expect(window.localStorage.getItem(SCAN_TONE_KEY)).toBe('paper')

    // A pinned tone survives a change of room; the hand wins over the hour.
    setTheme('light')
    expect(document.documentElement.dataset.scanTone).toBe('paper')
    setTheme('dark')
    expect(document.documentElement.dataset.scanTone).toBe('paper')
  })

  it('leaves one theme on the document at a time', () => {
    setTheme('light')
    expect(document.documentElement.dataset.theme).toBe('light')
    setTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('falls back to daylight where the platform cannot report a preference', () => {
    // The test environment has no `matchMedia`; neither does a locked-down kiosk browser.
    expect(systemIsDark()).toBe(false)
    setTheme('system')
    expect(document.documentElement.dataset.theme).toBe('light')
  })
})
