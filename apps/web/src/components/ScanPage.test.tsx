// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { useBlobUrl } from '@/lib/blobUrl'
import { ApiError } from '@/lib/errors'

import { ScanPage } from './ScanPage'

vi.mock('@/api/queries', () => ({ usePageImage: vi.fn() }))
vi.mock('@/lib/blobUrl', () => ({ useBlobUrl: vi.fn() }))

const PAGE: Page = {
  index: 0,
  width: 1000,
  height: 2000,
  blocks: [
    {
      block_id: 'b1',
      type: 'text',
      text: 'Оплата в течение 30 дней',
      bbox: [100, 200, 300, 500],
      tables: [],
    },
    {
      block_id: 'b2',
      type: 'text',
      text: 'Подписи сторон',
      bbox: [400, 800, 900, 900],
      tables: [],
    },
    { block_id: 'b0', type: 'text', text: 'Без координат', tables: [] },
  ],
}

function mockImage(overrides: Record<string, unknown> = {}) {
  vi.mocked(usePageImage).mockReturnValue({
    isPending: false,
    isError: false,
    error: null,
    data: new Blob(['scan']),
    refetch: vi.fn(),
    ...overrides,
  } as never)
  vi.mocked(useBlobUrl).mockReturnValue('blob:page')
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('ScanPage', () => {
  it('marks exactly the blocks a citation names', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} activeBlockIds={['b1']} />)

    expect(document.querySelector('[data-block-id="b1"]')).toHaveAttribute('data-active', 'true')
    expect(document.querySelector('[data-block-id="b2"]')).not.toHaveAttribute('data-active')
    expect(document.querySelector('[data-block-id="b0"]')).toBeNull()
  })

  it('shows the recognised text when a block is hovered', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} activeBlockIds={[]} />)

    fireEvent.mouseEnter(document.querySelector('[data-block-id="b1"]') as HTMLElement)

    expect(document.querySelector('[data-hover-text]')).toHaveTextContent(
      'Оплата в течение 30 дней',
    )
  })

  it('says so when the citation cannot be placed on this page', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} activeBlockIds={['gone']} />)

    expect(screen.getByText(/не удалось отметить/)).toBeInTheDocument()
  })

  it('keeps the text usable when the scan itself is gone', () => {
    mockImage({
      isError: true,
      data: undefined,
      error: new ApiError('blob is gone', { code: 'SourceGone', status: 410 }),
    })
    vi.mocked(useBlobUrl).mockReturnValue(undefined)

    render(<ScanPage documentId="doc-1" page={PAGE} />)

    expect(screen.getByText(/Скана этой страницы нет/)).toBeInTheDocument()
  })
})
