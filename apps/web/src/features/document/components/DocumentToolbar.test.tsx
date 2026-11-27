// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createRef } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { DocumentToolbar } from './DocumentToolbar'

const copyText = vi.hoisted(() => vi.fn(async () => true))
vi.mock('@/lib/clipboard', () => ({ copyText }))

const anchor = { offset: 0, width: 240, panel: { side: 'down' as const, size: 320 } }

/** The strip as the screen leaves it when nothing is open: only the actions are of interest. */
function toolbar(overrides: Partial<Parameters<typeof DocumentToolbar>[0]> = {}) {
  const props = {
    comparing: false,
    searchOpen: false,
    onToggleSearch: vi.fn(),
    outline: [],
    outlineCount: 0,
    outlineOpen: false,
    onToggleOutline: vi.fn(),
    outlineButtonRef: createRef<HTMLButtonElement>(),
    outlineAnchor: anchor,
    outlinePanelRef: createRef<HTMLDivElement>(),
    outlinePanelMore: false,
    outlineBreak: 0,
    outlineCurrent: null,
    outlineFilter: '',
    onOutlineFilter: vi.fn(),
    showOutlineFilter: false,
    onJumpToBlock: vi.fn(),
    jumpable: false,
    pagesOpen: false,
    onTogglePages: vi.fn(),
    pagesButtonRef: createRef<HTMLButtonElement>(),
    pagesAnchor: anchor,
    pagesRef: createRef<HTMLDivElement>(),
    pageCount: 3,
    currentPage: 1,
    onGoToPage: vi.fn(),
    allowed: false,
    onLeave: vi.fn(),
    onRename: vi.fn(),
    onReread: vi.fn(),
    onDelete: vi.fn(),
    canAsk: false,
    onAsk: vi.fn(),
    originalAvailable: false,
    downloading: false,
    onDownload: vi.fn(),
    ...overrides,
  }
  render(<DocumentToolbar {...props} />)
  return props
}

async function open() {
  await userEvent.click(screen.getByRole('button', { name: 'Действия с документом' }))
}

describe('DocumentToolbar, the acts the reader was missing', () => {
  it('offers the corpus under the strip when the document had no answer', async () => {
    const onSearchAll = vi.fn()
    toolbar({ searchOpen: true, findBar: <p>капсула</p>, findDeadEnd: { onSearchAll } })

    // The row answers for the capsule: it says the document had nothing, out loud.
    expect(screen.getByText('В этом документе совпадений нет.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Искать во всех документах' }))
    expect(onSearchAll).toHaveBeenCalledTimes(1)
  })

  it('does not claim for the whole document what only the loaded pages were asked', () => {
    // A window of two pages out of a hundred cannot answer for the other ninety-eight.
    toolbar({
      searchOpen: true,
      findBar: <p>капсула</p>,
      findDeadEnd: { onSearchAll: vi.fn(), windowed: true },
    })

    expect(screen.getByText('На показанных страницах совпадений нет.')).toBeInTheDocument()
    expect(screen.queryByText('В этом документе совпадений нет.')).not.toBeInTheDocument()
  })

  it('says nothing about the corpus while the search is closed or still finding', () => {
    toolbar({ findDeadEnd: { onSearchAll: vi.fn() } })
    expect(
      screen.queryByRole('button', { name: 'Искать во всех документах' }),
    ).not.toBeInTheDocument()
  })

  it('offers a question about this document only to a token that may ask', async () => {
    const onAsk = vi.fn()
    toolbar({ canAsk: true, onAsk })
    await open()

    await userEvent.click(screen.getByRole('menuitem', { name: 'Спросить по документу' }))
    expect(onAsk).toHaveBeenCalledTimes(1)
  })

  it('does not offer a question a read-only token cannot ask', async () => {
    toolbar({ canAsk: false })
    await open()

    expect(
      screen.queryByRole('menuitem', { name: 'Спросить по документу' }),
    ).not.toBeInTheDocument()
  })

  it('offers the original only for a format the server can hand back', async () => {
    // The server answers 415 for anything but a PDF or a raster: a button that promises a
    // file where none can come is worse than no button.
    toolbar({ originalAvailable: false })
    await open()

    expect(screen.queryByRole('menuitem', { name: 'Скачать оригинал' })).not.toBeInTheDocument()
  })

  it('asks for the file once and says it is on its way', async () => {
    const onDownload = vi.fn()
    toolbar({ originalAvailable: true, onDownload })
    await open()

    await userEvent.click(screen.getByRole('menuitem', { name: 'Скачать оригинал' }))
    expect(onDownload).toHaveBeenCalledTimes(1)
  })

  it('will not start a second download while the first one is still coming', async () => {
    toolbar({ originalAvailable: true, downloading: true })
    await open()

    expect(screen.getByRole('menuitem', { name: 'Скачиваю…' })).toBeDisabled()
  })

  it('copies the address, which already holds the page and the view', async () => {
    // The place is the URL (ADR-0030): there is nothing else to serialise.
    copyText.mockClear()
    toolbar()
    await open()

    await userEvent.click(screen.getByRole('menuitem', { name: 'Скопировать ссылку' }))
    expect(copyText).toHaveBeenCalledWith(window.location.href)
    expect(await screen.findByText('Ссылка скопирована')).toBeInTheDocument()
  })

  it('says out loud when the copy was refused', async () => {
    copyText.mockResolvedValueOnce(false)
    toolbar()
    await open()

    await userEvent.click(screen.getByRole('menuitem', { name: 'Скопировать ссылку' }))
    expect(await screen.findByText('Ссылка не скопировалась')).toBeInTheDocument()
  })

  it('keeps the back label visible on wide viewports in split compare mode', () => {
    toolbar({ comparing: true })

    const back = screen.getByRole('button', { name: 'Назад' })
    const label = back.querySelector('span:last-child')
    expect(label).toHaveTextContent('Назад')
    expect(label?.className).toContain('lg:inline')
    expect(label?.className).not.toBe('hidden')
  })
})
