// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { usePageImage } from '@/api/queries'
import type { Page } from '@/api/types'
import { useBlobUrl } from '@/hooks/useBlobUrl'
import { ApiError } from '@/lib/errors'

import { ScanPage } from './ScanPage'

vi.mock('@/api/queries', () => ({ usePageImage: vi.fn() }))
vi.mock('@/hooks/useBlobUrl', () => ({ useBlobUrl: vi.fn() }))

const PAGE: Page = {
  index: 0,
  width: 1000,
  height: 2000,
  blocks: [
    {
      block_id: 'b1',
      type: 'text',
      text: 'Оплата в течение 30 дней',
      text_plain: 'Оплата в течение 30 дней',
      bbox: [100, 200, 300, 500],
      tables: [],
    },
    {
      block_id: 'b2',
      type: 'text',
      text: 'Подписи сторон',
      text_plain: 'Подписи сторон',
      bbox: [400, 800, 900, 900],
      tables: [],
    },
    {
      block_id: 'b0',
      type: 'text',
      text: 'Без координат',
      text_plain: 'Без координат',
      tables: [],
    },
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

  it('provides the recognised text for each block via aria-label', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} activeBlockIds={[]} />)

    expect(document.querySelector('[data-block-id="b1"]')).toHaveAttribute(
      'aria-label',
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

  it('reads the rectangle a person drew, in page units', () => {
    mockImage()
    const onSelectRegion = vi.fn()
    render(<ScanPage documentId="doc-1" page={PAGE} onSelectRegion={onSelectRegion} />)

    const figure = document.querySelector('figure') as HTMLElement
    // The raster is drawn 500px wide for a 1000x2000 page: the drag is measured against the
    // drawn size, and the answer must be in the page's own units.
    figure.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 500,
        height: 1000,
        right: 500,
        bottom: 1000,
        x: 0,
        y: 0,
      }) as DOMRect

    fireEvent.pointerDown(figure, { clientX: 50, clientY: 100, pointerId: 1 })
    fireEvent.pointerMove(figure, { clientX: 150, clientY: 300, pointerId: 1 })
    fireEvent.pointerUp(figure, { clientX: 150, clientY: 300, pointerId: 1 })

    expect(onSelectRegion).toHaveBeenCalledWith({ x0: 100, y0: 200, x1: 300, y1: 600 })
  })

  it('ignores a click that slipped on the scan', () => {
    mockImage()
    const onSelectRegion = vi.fn()
    render(<ScanPage documentId="doc-1" page={PAGE} onSelectRegion={onSelectRegion} />)

    const figure = document.querySelector('figure') as HTMLElement
    figure.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 500,
        height: 1000,
        right: 500,
        bottom: 1000,
        x: 0,
        y: 0,
      }) as DOMRect

    fireEvent.pointerDown(figure, { clientX: 50, clientY: 100, pointerId: 1 })
    fireEvent.pointerUp(figure, { clientX: 51, clientY: 101, pointerId: 1 })

    expect(onSelectRegion).not.toHaveBeenCalled()
  })

  it('does not offer a rectangle where a page cannot be corrected', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} />)

    expect(document.querySelector('[data-region-select]')).toBeNull()
  })

  it('still reads the rectangle when the browser refuses to capture the pointer', () => {
    mockImage()
    const onSelectRegion = vi.fn()
    render(<ScanPage documentId="doc-1" page={PAGE} onSelectRegion={onSelectRegion} />)

    const figure = document.querySelector('figure') as HTMLElement
    figure.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 500,
        height: 1000,
        right: 500,
        bottom: 1000,
        x: 0,
        y: 0,
      }) as DOMRect
    // A pointer the browser does not own (a test, a stylus that was lifted) makes
    // `setPointerCapture` throw; that must not cost the person the rectangle they drew.
    figure.setPointerCapture = () => {
      throw new DOMException('InvalidPointerId', 'NotFoundError')
    }

    fireEvent.pointerDown(figure, { clientX: 50, clientY: 100, pointerId: 1 })
    fireEvent.pointerMove(figure, { clientX: 150, clientY: 300, pointerId: 1 })
    fireEvent.pointerUp(figure, { clientX: 150, clientY: 300, pointerId: 1 })

    expect(onSelectRegion).toHaveBeenCalledWith({ x0: 100, y0: 200, x1: 300, y1: 600 })
  })

  it('reveals block type and edit button on hover and triggers edit on click', () => {
    mockImage()
    const onEditBlock = vi.fn()
    render(<ScanPage documentId="doc-1" page={PAGE} onEditBlock={onEditBlock} />)

    const blockRect = document.querySelector('[data-block-id="b1"]') as SVGElement
    expect(blockRect).toBeInTheDocument()

    // Hover reveals edit chip
    fireEvent.pointerEnter(blockRect)
    const editBtn = screen.getByRole('button', { name: /Правка/ })
    expect(editBtn).toBeInTheDocument()
    expect(screen.getByText('текст')).toBeInTheDocument()

    // Click edit chip
    fireEvent.click(editBtn)
    expect(onEditBlock).toHaveBeenCalledWith('b1')

    // Click directly on rect also triggers edit
    fireEvent.click(blockRect)
    expect(onEditBlock).toHaveBeenCalledWith('b1')
  })
})
