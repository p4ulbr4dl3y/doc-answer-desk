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

  it('shows floating tooltip near cursor when a block is hovered in both scan and split modes', () => {
    mockImage()
    // Test 1: Plain scan mode without onSelectRegion
    const { unmount } = render(<ScanPage documentId="doc-1" page={PAGE} activeBlockIds={[]} />)

    const block = document.querySelector('[data-block-id="b1"]') as HTMLElement
    expect(block).toBeInTheDocument()

    fireEvent.pointerEnter(block, { clientX: 250, clientY: 180 })
    let tooltip = screen.getByRole('tooltip')
    expect(tooltip).toBeInTheDocument()
    expect(tooltip).toHaveTextContent('Оплата в течение 30 дней')
    expect(tooltip).toHaveTextContent('текст')

    fireEvent.pointerLeave(block)
    expect(screen.queryByRole('tooltip')).toBeNull()
    unmount()

    // Test 2: Split mode with onSelectRegion present
    const onSelectRegion = vi.fn()
    render(<ScanPage documentId="doc-1" page={PAGE} onSelectRegion={onSelectRegion} />)

    const blockSplit = document.querySelector('[data-block-id="b1"]') as HTMLElement
    fireEvent.pointerEnter(blockSplit, { clientX: 250, clientY: 180 })
    tooltip = screen.getByRole('tooltip')
    expect(tooltip).toBeInTheDocument()
    expect(tooltip).toHaveTextContent('Оплата в течение 30 дней')
  })

  it('reads a table block in the tooltip as a row, not as markup', () => {
    // The hover printed the stored `<table><tr><td>`: the one place in the product where
    // markup reached the screen. `text_plain` is what the server already sends (ADR-0098).
    mockImage()
    const page: Page = {
      ...PAGE,
      blocks: [
        {
          block_id: 't1',
          type: 'table',
          text: '<table><tr><td>Аренда</td><td>120 000</td></tr></table>',
          text_plain: 'Аренда\u00a0·\u00a0120 000',
          bbox: [100, 200, 900, 500],
          tables: [],
        },
      ],
    }
    render(<ScanPage documentId="doc-1" page={page} activeBlockIds={[]} />)

    const block = document.querySelector('[data-block-id="t1"]') as HTMLElement
    fireEvent.pointerEnter(block, { clientX: 250, clientY: 180 })

    const tooltip = screen.getByRole('tooltip')
    expect(tooltip).toHaveTextContent('Аренда')
    expect(tooltip).toHaveTextContent('120 000')
    expect(tooltip).not.toHaveTextContent('<td>')
    expect(block.getAttribute('aria-label')).not.toContain('<')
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

  it('pins the block popover on click and saves inline corrections', async () => {
    mockImage()
    const onSaveBlock = vi.fn().mockResolvedValue(true)
    render(<ScanPage documentId="doc-1" page={PAGE} onSaveBlock={onSaveBlock} />)

    const block = document.querySelector('[data-block-id="b1"]') as HTMLElement
    fireEvent.click(block)

    const popover = document.querySelector('[data-pinned-block-popover="true"]')
    expect(popover).toBeInTheDocument()

    const textarea = screen.getByPlaceholderText('Текст блока…') as HTMLTextAreaElement
    expect(textarea.value).toBe('Оплата в течение 30 дней')

    // Edit text
    fireEvent.change(textarea, { target: { value: 'Оплата в течение 45 дней' } })

    // Save
    const saveBtn = screen.getByRole('button', { name: 'Сохранить' })
    fireEvent.click(saveBtn)

    expect(onSaveBlock).toHaveBeenCalledWith('b1', 'Оплата в течение 45 дней', 'text')
  })

  it('closes pinned popover on Escape', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} />)

    const block = document.querySelector('[data-block-id="b1"]') as HTMLElement
    fireEvent.click(block)

    expect(document.querySelector('[data-pinned-block-popover="true"]')).toBeInTheDocument()

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('[data-pinned-block-popover="true"]')).toBeNull()
  })

  it('deletes block with confirmation inline', async () => {
    mockImage()
    const onDeleteBlock = vi.fn().mockResolvedValue(true)
    const onSaveBlock = vi.fn().mockResolvedValue(true)
    render(
      <ScanPage
        documentId="doc-1"
        page={PAGE}
        onSaveBlock={onSaveBlock}
        onDeleteBlock={onDeleteBlock}
      />,
    )

    const block = document.querySelector('[data-block-id="b1"]') as HTMLElement
    fireEvent.click(block)

    expect(document.querySelector('[data-pinned-block-popover="true"]')).toBeInTheDocument()

    // Click "Удалить" button to trigger confirmation
    const deleteBtn = screen.getByRole('button', { name: 'Удалить' })
    fireEvent.click(deleteBtn)

    // Confirmation text and ConfirmInline should appear
    expect(screen.getByText('Удалить блок?')).toBeInTheDocument()

    // Confirm deletion
    const confirmBtn = screen.getByRole('button', { name: 'Удалить' })
    fireEvent.click(confirmBtn)

    expect(onDeleteBlock).toHaveBeenCalledWith('b1')
  })

  it('renders region popover with spinner when region is busy', () => {
    mockImage()
    render(
      <ScanPage
        documentId="doc-1"
        page={PAGE}
        region={{ x0: 100, y0: 200, x1: 300, y1: 400 }}
        regionBusy={true}
      />,
    )

    const popover = document.querySelector('[data-region-popover="true"]')
    expect(popover).toBeInTheDocument()
    expect(screen.getByText('Новый блок')).toBeInTheDocument()
    expect(screen.getAllByText('Читаю область…')).toHaveLength(1)
  })

  it('renders region popover with recognized text and adds block', async () => {
    mockImage()
    const onAddRegionBlock = vi.fn().mockResolvedValue(true)
    const onDismissRegion = vi.fn()
    const region = { x0: 100, y0: 200, x1: 300, y1: 400 }

    render(
      <ScanPage
        documentId="doc-1"
        page={PAGE}
        region={region}
        regionBusy={false}
        regionTexts={['Распознанный заголовок']}
        onAddRegionBlock={onAddRegionBlock}
        onDismissRegion={onDismissRegion}
      />,
    )

    const popover = document.querySelector('[data-region-popover="true"]')
    expect(popover).toBeInTheDocument()

    const textarea = screen.getByPlaceholderText('Текст блока…') as HTMLTextAreaElement
    expect(textarea.value).toBe('Распознанный заголовок')

    const addBtn = screen.getByRole('button', { name: 'Добавить блок' })
    fireEvent.click(addBtn)

    expect(onAddRegionBlock).toHaveBeenCalledWith('Распознанный заголовок', 'text', region)
  })

  it('dismisses region on Escape', () => {
    mockImage()
    const onDismissRegion = vi.fn()
    render(
      <ScanPage
        documentId="doc-1"
        page={PAGE}
        region={{ x0: 100, y0: 200, x1: 300, y1: 400 }}
        onDismissRegion={onDismissRegion}
      />,
    )

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onDismissRegion).toHaveBeenCalled()
  })

  it('renders compact expand button and opens expanded viewer on click', () => {
    mockImage()
    render(<ScanPage documentId="doc-1" page={PAGE} expandable={true} />)

    const expandBtn = screen.getByRole('button', { name: 'Развернуть скан' })
    expect(expandBtn).toBeInTheDocument()
    expect(expandBtn).toHaveAttribute('title', 'Развернуть скан')

    fireEvent.click(expandBtn)
    expect(document.querySelector('[role="dialog"]')).toBeInTheDocument()
  })
})
