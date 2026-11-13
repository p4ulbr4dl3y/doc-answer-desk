// @vitest-environment jsdom
import { render } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { useBlobUrl } from '@/hooks/useBlobUrl'

import { ScanPage } from './ScanPage'

vi.mock('@/api/queries', () => ({ usePageImage: vi.fn() }))
vi.mock('@/hooks/useBlobUrl', () => ({ useBlobUrl: vi.fn() }))

/** The page's geometry, which the server sends before the raster it describes. */
const PAGE: Page = { index: 0, width: 1000, height: 2000, blocks: [] }

beforeEach(() => {
  vi.clearAllMocks()
})

describe('a scan on its way', () => {
  it("holds the page's own shape, so the text beside it does not jump", () => {
    vi.mocked(usePageImage).mockReturnValue({
      isPending: true,
      isError: false,
      error: null,
      data: undefined,
      refetch: vi.fn(),
    } as never)
    vi.mocked(useBlobUrl).mockReturnValue(undefined)

    const { container } = render(<ScanPage documentId="doc-1" page={PAGE} />)
    const box = container.querySelector('[data-scan-placeholder="true"]') as HTMLElement

    // 1000 × 2000: the space the scan will take is known before the scan arrives.
    expect(box.getAttribute('style')).toContain('aspect-ratio: 1000 / 2000')
    expect(box.textContent).toContain('Загружаю скан…')
  })

  it('reserves nothing it cannot measure, and still says it is loading', () => {
    vi.mocked(usePageImage).mockReturnValue({
      isPending: true,
      isError: false,
      error: null,
      data: undefined,
      refetch: vi.fn(),
    } as never)
    vi.mocked(useBlobUrl).mockReturnValue(undefined)

    const { container } = render(
      <ScanPage documentId="doc-1" page={{ ...PAGE, width: 0, height: 0 }} />,
    )
    const box = container.querySelector('[data-scan-placeholder="true"]') as HTMLElement

    // A page without geometry reserves a spinner's height rather than a ratio it guessed.
    expect(box.getAttribute('style')).toBeNull()
    expect(box.textContent).toContain('Загружаю скан…')
  })
})
