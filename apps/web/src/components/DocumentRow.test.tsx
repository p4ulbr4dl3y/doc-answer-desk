// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DocumentInfo } from '@/api/types'
import { DocumentRow } from '@/components/DocumentRow'

// The row is a link and a checkbox; neither needs a router or a store to be judged for
// what it prints and what it says about itself.
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, ...rest }: { to: string; children: React.ReactNode }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}))

function document(overrides: Partial<DocumentInfo> = {}): DocumentInfo {
  return {
    document_id: '0a33966496462078',
    chunks: 412,
    page_from: 1,
    page_to: 56,
    source: 'upload:konst.pdf',
    source_name: 'konst.pdf',
    display_name: 'КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ',
    title: 'КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ',
    title_source: 'ocr',
    heading: '',
    origin: 'upload',
    attrs: {},
    ...overrides,
  } as DocumentInfo
}

const noop = () => {}

function renderRow(overrides: Partial<Parameters<typeof DocumentRow>[0]> = {}) {
  return render(
    <ul>
      <DocumentRow
        document={document()}
        selected={false}
        onSelect={noop}
        onRename={async () => {}}
        onFilterTag={noop}
        activeTags={[]}
        canRename
        {...overrides}
      />
    </ul>,
  )
}

describe('a document row', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  describe('under an order by arrival', () => {
    // Noon three local days ago: a calendar day that does not depend on the test's zone.
    const added = new Date()
    added.setDate(added.getDate() - 3)
    added.setHours(12, 0, 0, 0)
    const day = new Intl.DateTimeFormat('ru-RU', {
      day: 'numeric',
      month: 'long',
      ...(added.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }),
    }).format(added)

    it('prints the day it was sorted by, after the pages', () => {
      const { container } = renderRow({
        document: document({ added_at: added.toISOString() }),
        showAdded: true,
      })
      const meta = container.querySelector('p.numeric')
      expect(meta?.getAttribute('title')).toBe(`стр. 2–57 · ${day}`)
      // A screen reader meets the row without the control that explains the bare day.
      expect(meta?.textContent).toBe(`стр. 2–57 · добавлен ${day}`)
    })

    it('keeps the date out of a list ordered by anything else', () => {
      const { container } = renderRow({ document: document({ added_at: added.toISOString() }) })
      expect(container.querySelector('p.numeric')?.textContent).toBe('стр. 2–57')
    })

    it('prints no day for a row the server could not date', () => {
      const { container } = renderRow({ document: document({ added_at: null }), showAdded: true })
      expect(container.querySelector('p.numeric')?.textContent).toBe('стр. 2–57')
    })
  })

  it('says whether it is chosen, instead of painting two different colours', () => {
    // The row hands the decision to one class (`row-lift`), which mixes towards the ink:
    // the page ground is darker than the card in the dark theme, so a chosen row painted
    // with `bg-paper` was a hole rather than a mark.
    const { container } = renderRow({ selected: true })
    expect(container.querySelector('li')?.getAttribute('data-picked')).toBe('true')

    const plain = renderRow()
    expect(plain.container.querySelector('li')?.getAttribute('data-picked')).toBe('false')
  })

  it('prints the file only when the name cannot tell two rows apart', () => {
    // A row that is alone in the list says its name and its pages; the ingest key under it
    // is a second name for the same document.
    const alone = renderRow()
    expect(alone.container.textContent).not.toContain('konst.pdf')
    alone.unmount()

    const twin = renderRow({ showSource: true, sourceLabel: 'konst.pdf' })
    expect(twin.container.textContent).toContain('konst.pdf')
  })

  it('takes the selected state from the pointer as well as the caller', async () => {
    const onSelect = vi.fn()
    renderRow({ onSelect })
    await userEvent.click(screen.getByRole('checkbox'))
    expect(onSelect).toHaveBeenCalledWith('0a33966496462078', true)
  })

  it('renames in place and cancels with the keyboard', async () => {
    renderRow()
    await userEvent.click(screen.getByRole('button', { name: /Переименовать/ }))
    const field = screen.getByDisplayValue('КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ')
    await userEvent.clear(field)
    await userEvent.type(field, 'Конституция')
    expect(screen.getByDisplayValue('Конституция')).toBe(field)

    await userEvent.keyboard('{Escape}')
    expect(screen.queryByDisplayValue('Конституция')).toBeNull()
    expect(screen.getByRole('link', { name: 'КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ' })).toBeTruthy()
  })

  describe('with a heading the OCR read and nobody adopted', () => {
    const unnamed = document({
      display_name: 'scan_0041.pdf',
      source: 'upload:scan_0041.pdf',
      source_name: 'scan_0041.pdf',
      title: 'Договор аренды',
      title_source: 'ocr',
      heading: 'Договор аренды',
    })

    it('is called by its file and prints the heading under the name', () => {
      renderRow({ document: unnamed })
      expect(screen.getByRole('link', { name: 'scan_0041.pdf' })).toBeTruthy()
      expect(screen.getByText('Договор аренды')).toBeTruthy()
    })

    it('fills the field with the heading, so it can be corrected before it is the name', async () => {
      const onRename = vi.fn().mockResolvedValue(undefined)
      renderRow({ document: unnamed, onRename })

      await userEvent.click(screen.getByRole('button', { name: /Переименовать/ }))
      await userEvent.click(screen.getByRole('button', { name: 'Взять заголовок' }))
      expect(screen.getByDisplayValue('Договор аренды')).toBeTruthy()
      // The field already holds it: the offer has nothing left to do.
      expect(screen.queryByRole('button', { name: 'Взять заголовок' })).toBeNull()

      await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
      expect(onRename).toHaveBeenCalledWith('0a33966496462078', 'Договор аренды')
    })

    it('stops offering once a person has named the document', async () => {
      renderRow({
        document: {
          ...unnamed,
          display_name: 'Мой акт',
          title: 'Мой акт',
          title_source: 'uploader',
        },
      })
      expect(screen.queryByText('Договор аренды')).toBeNull()
      await userEvent.click(screen.getByRole('button', { name: /Переименовать/ }))
      expect(screen.queryByRole('button', { name: 'Взять заголовок' })).toBeNull()
    })
  })

  it('does not open the document when the click ended a selection', async () => {
    // The reader dragged across the heading to copy it; releasing the button arrives as a
    // click on the link, and navigating away would throw the selection out.
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: false,
      toString: () => 'КОНСТИТУЦИЯ',
    } as Selection)
    const { container } = renderRow({ document: document({ heading: 'Глава 1' }) })

    const link = container.querySelector('a[href="/corpus/$documentId"]') as HTMLAnchorElement
    const event = new MouseEvent('click', { bubbles: true, cancelable: true })
    link.dispatchEvent(event)

    expect(event.defaultPrevented).toBe(true)
    spy.mockRestore()
  })

  it('opens the document on an ordinary click with nothing selected', () => {
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: true,
      toString: () => '',
    } as Selection)
    const { container } = renderRow()

    const link = container.querySelector('a[href="/corpus/$documentId"]') as HTMLAnchorElement
    const event = new MouseEvent('click', { bubbles: true, cancelable: true })
    link.dispatchEvent(event)

    expect(event.defaultPrevented).toBe(false)
    spy.mockRestore()
  })

  it('keeps the heading and the facts above the link cover', () => {
    // The cover takes the pointer before the text under it does; without lifting the text a
    // drag would start a navigation instead of a selection.
    const { container } = renderRow({
      document: document({ heading: 'Глава 1', attrs: {} }),
    })

    const lifted = Array.from(container.querySelectorAll('p')).filter((node) =>
      node.className.includes('z-[1]'),
    )
    expect(lifted.length).toBeGreaterThan(0)
  })
})
