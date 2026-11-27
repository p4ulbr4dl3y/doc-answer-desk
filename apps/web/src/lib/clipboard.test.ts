// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { copyText } from './clipboard'

/** jsdom reports no secure context; the product runs on both kinds of origin. */
function setSecureContext(value: boolean) {
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value })
}

function setClipboard(value: unknown) {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value })
}

afterEach(() => {
  setSecureContext(false)
  setClipboard(undefined)
  document.body.replaceChildren()
  vi.restoreAllMocks()
})

describe('copyText', () => {
  it('uses the modern clipboard where the browser offers it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    setSecureContext(true)
    setClipboard({ writeText })

    await expect(copyText('ответ')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalledWith('ответ')
  })

  it('copies through a selection when the origin is not secure', async () => {
    // A phone opening the dev server by its LAN address has no `navigator.clipboard` at all.
    setSecureContext(false)
    setClipboard(undefined)
    let copied = ''
    document.execCommand = vi.fn(() => {
      copied = (document.activeElement as HTMLTextAreaElement).value
      return true
    })

    await expect(copyText('договор')).resolves.toBe(true)
    expect(copied).toBe('договор')
    expect(document.querySelector('textarea')).toBeNull()
  })

  it('falls back when the modern clipboard is denied', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'))
    setSecureContext(true)
    setClipboard({ writeText })
    document.execCommand = vi.fn(() => true)

    await expect(copyText('ответ')).resolves.toBe(true)
    expect(writeText).toHaveBeenCalled()
    expect(document.execCommand).toHaveBeenCalledWith('copy')
  })

  it('reports a failure instead of pretending to copy', async () => {
    setSecureContext(false)
    setClipboard(undefined)
    document.execCommand = vi.fn(() => false)

    await expect(copyText('ответ')).resolves.toBe(false)
  })
})
