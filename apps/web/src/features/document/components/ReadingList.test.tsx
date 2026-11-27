// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import type { Page } from '@/api/types'
import { PageMark } from './parts'
import { ReadingList, type PageEditing, type PageRow } from './ReadingList'

function withQuery() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }
}

const PAGE: Page = {
  index: 1,
  width: 1000,
  height: 1400,
  blocks: [
    {
      block_id: 'b1',
      kind: 'paragraph',
      tight: false,
      type: 'text',
      bbox: [0.1, 0.1, 0.9, 0.9],
      text: 'Текст первой страницы',
      text_plain: 'Текст первой страницы',
      tables: [],
    },
  ],
}

const ROWS: PageRow[] = [
  {
    page: PAGE,
    blocks: [{ kind: 'paragraph', text: 'Текст первой страницы', id: 'b1' }],
  },
]

function makeEditing(overrides: Partial<PageEditing> = {}): PageEditing {
  return {
    allowed: true,
    editing: null,
    correctionsByPage: new Map(),
    saving: false,
    restoring: false,
    rereading: false,
    seed: null,
    query: '',
    mode: 'text',
    scanAvailable: true,
    documentId: 'doc-1',
    onModeChange: vi.fn(),
    onOpenEditor: vi.fn(),
    onSave: vi.fn().mockResolvedValue({ saved: true }),
    onCancel: vi.fn(),
    onReload: vi.fn(),
    onRestore: vi.fn(),
    onReread: vi.fn(),
    ...overrides,
  }
}

describe('ReadingList', () => {
  it('renders standard page-sheet in text mode', () => {
    const { container } = render(
      <ReadingList
        pages={ROWS}
        multiPage={false}
        editing={makeEditing({ mode: 'text' })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )

    const item = container.querySelector('#page-1')
    expect(item).not.toBeNull()
    expect(item?.className).toContain('page-sheet')
    expect(item?.className).not.toContain('page-sheet-scan')
  })

  it('adds page-sheet-scan class in scan mode for full bleed', () => {
    const { container } = render(
      <ReadingList
        pages={ROWS}
        multiPage={false}
        editing={makeEditing({ mode: 'scan' })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )

    const item = container.querySelector('#page-1')
    expect(item).not.toBeNull()
    expect(item?.className).toContain('page-sheet')
    expect(item?.className).toContain('page-sheet-scan')
  })

  it('keeps standard page-sheet while editing a page in scan mode', () => {
    const { container } = render(
      <ReadingList
        pages={ROWS}
        multiPage={false}
        editing={makeEditing({ mode: 'scan', editing: 1 })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )

    const item = container.querySelector('#page-1')
    expect(item).not.toBeNull()
    expect(item?.className).toContain('page-sheet')
    expect(item?.className).not.toContain('page-sheet-scan')
  })

  it('renders full-width PageMark in scan mode', () => {
    const { container } = render(
      <ReadingList
        pages={ROWS}
        multiPage={true}
        editing={makeEditing({ mode: 'scan' })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )

    const mark = container.querySelector('.page-mark')
    expect(mark).not.toBeNull()
    expect(mark?.className).toContain('max-w-none')
    expect(mark?.className).toContain('pt-6')
    expect(mark?.className).toContain('md:pt-10')
    expect(mark?.className).toContain('pb-2')
    expect(mark?.className).toContain('md:px-[var(--pad-sheet)]')
    expect(mark?.className).not.toContain('max-w-measure')
    expect(mark?.className).not.toContain('border-b')
  })

  it('renders constrained PageMark in text mode', () => {
    const { container } = render(
      <ReadingList
        pages={ROWS}
        multiPage={true}
        editing={makeEditing({ mode: 'text' })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )

    const mark = container.querySelector('.page-mark')
    expect(mark).not.toBeNull()
    expect(mark?.className).toContain('max-w-measure')
    expect(mark?.className).not.toContain('max-w-none')
    expect(mark?.className).toContain('border-b')
  })

  it('renders tight PageMark with px-5 in split mode', () => {
    const { container } = render(<PageMark index={0} bleed tight />)
    const mark = container.querySelector('.page-mark')
    expect(mark?.className).toContain('px-5')
    expect(mark?.className).toContain('pt-6')
    expect(mark?.className).toContain('md:pt-10')
    expect(mark?.className).toContain('pb-2')
    expect(mark?.className).not.toContain('var(--pad-sheet)')
  })
})

describe('scan bleed fallback', () => {
  it('keeps normal sheet spacing if scans are unavailable', () => {
    const { container } = render(
      <ReadingList
        pages={ROWS}
        multiPage
        editing={makeEditing({ mode: 'scan', scanAvailable: false })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )
    expect(container.querySelector('#page-1')?.className).not.toContain('page-sheet-scan')
    expect(container.querySelector('.page-mark')?.className).toContain('max-w-measure')
  })

  it('renders scan full-bleed for a zero-block page when scan mode is active', () => {
    const { container } = render(
      <ReadingList
        pages={[{ page: PAGE, blocks: [] }]}
        multiPage
        editing={makeEditing({ mode: 'scan' })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )
    expect(container.querySelector('#page-1')?.className).toContain('page-sheet-scan')
    expect(container.querySelector('.page-mark')?.className).toContain('max-w-none')
  })

  it('keeps normal sheet spacing for an empty page in text mode', () => {
    const { container, getByText } = render(
      <ReadingList
        pages={[{ page: PAGE, blocks: [] }]}
        multiPage
        editing={makeEditing({ mode: 'text' })}
        listRef={{ current: null }}
      />,
      { wrapper: withQuery() },
    )
    expect(container.querySelector('#page-1')?.className).not.toContain('page-sheet-scan')
    expect(container.querySelector('.page-mark')?.className).toContain('max-w-measure')
    expect(getByText(/На этой странице нет распознанного текста/)).toBeInTheDocument()
  })
})
