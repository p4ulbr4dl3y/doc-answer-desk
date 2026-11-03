// @vitest-environment node
import { describe, expect, it } from 'vitest'

import { ApiError } from '@/lib/errors'

import { mayRetryRaster, pageHasNoRaster } from './queries'

const error = (status: number) => new ApiError('failed', { code: `http_${status}`, status })

describe('mayRetryRaster', () => {
  it('does not ask again for a page that has no raster and never will', () => {
    expect(pageHasNoRaster(error(410))).toBe(true)
    expect(mayRetryRaster(0, error(410))).toBe(false)
    expect(mayRetryRaster(0, error(415))).toBe(false)
  })

  it('asks again when the server failed on a page it does have', () => {
    // A 422 here was a renderer that could not open the file on the first ask: the scan
    // existed, and a probe that gave up on it hid the scan behind a text-only page.
    expect(mayRetryRaster(0, error(422))).toBe(true)
    expect(mayRetryRaster(1, error(500))).toBe(true)
  })

  it('gives up after the second attempt', () => {
    expect(mayRetryRaster(2, error(500))).toBe(false)
  })
})
