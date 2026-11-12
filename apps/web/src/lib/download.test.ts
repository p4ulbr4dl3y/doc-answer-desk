// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { saveAs } from './download'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('saveAs', () => {
  it('names the file and clicks an anchor that is in the document', () => {
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:sheet')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const clicked: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      // A detached anchor never starts a download in Firefox.
      expect(this.isConnected).toBe(true)
      clicked.push(`${this.download}=${this.href}`)
    })

    saveAs(new Blob(['x']), 'таблица.xlsx')

    expect(create).toHaveBeenCalled()
    expect(clicked).toEqual(['таблица.xlsx=blob:sheet'])
    // The revoke waits for the navigation to take the bytes, and for nothing else.
    expect(revoke).not.toHaveBeenCalled()
    vi.useFakeTimers()
    saveAs(new Blob(['x']), 'a.xlsx')
    vi.runAllTimers()
    expect(revoke).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
  })
})
