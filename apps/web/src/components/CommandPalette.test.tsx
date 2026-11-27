// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DocumentInfo, SessionInfo } from '@/api/types'

import { PaletteDialog } from './CommandPalette'

const DOCUMENTS = [
  {
    document_id: 'doc-1',
    display_name: 'Договор аренды',
    title: 'Договор аренды',
    source: 'upload:dogovor.pdf',
    source_name: 'dogovor.pdf',
    chunks: 1,
    page_from: 0,
    page_to: 0,
    content_hash: '',
    title_source: 'ocr',
    heading: '',
    origin: 'upload',
    attrs: {},
  } as DocumentInfo,
]

const SESSIONS = [
  {
    session_id: 'session-1',
    title: 'Сроки оплаты',
    started_at: '2026-11-01T08:00:00Z',
    model: 'fake',
    namespace: 'default',
    pipeline_hash: 'hash',
  } as SessionInfo,
]

function dialog(props: Partial<Parameters<typeof PaletteDialog>[0]> = {}) {
  const onPick = vi.fn()
  const onClose = vi.fn()
  render(
    <PaletteDialog
      documents={DOCUMENTS}
      sessions={SESSIONS}
      loading={false}
      onPick={onPick}
      onClose={onClose}
      {...props}
    />,
  )
  return { onPick, onClose }
}

beforeEach(() => {
  // jsdom has no layout, so there is nothing to scroll into view.
  Element.prototype.scrollIntoView = vi.fn()
})

describe('PaletteDialog', () => {
  it('focuses the query box and selects the first item', () => {
    dialog()
    const input = screen.getByRole('combobox', { name: 'Найти документ, диалог или действие' })
    expect(input).toHaveFocus()
    expect(input).toHaveAttribute('aria-activedescendant', 'palette-option-action:new-chat')
  })

  it('shows the fixed groups in order', () => {
    dialog()
    for (const label of ['Действия', 'Документы', 'Диалоги']) {
      expect(screen.getByRole('group', { name: label })).toBeInTheDocument()
    }
    const documents = screen.getByRole('group', { name: 'Документы' })
    expect(within(documents).getByText('Договор аренды')).toBeInTheDocument()
  })

  it('filters the list and hides the groups that no longer match', async () => {
    dialog()
    const input = screen.getByRole('combobox')
    await userEvent.type(input, 'договор')

    expect(screen.getAllByRole('option')).toHaveLength(1)
    expect(screen.getByRole('option', { name: /Договор аренды/ })).toBeInTheDocument()
    expect(screen.queryByText('Действия')).not.toBeInTheDocument()
    expect(input).toHaveAttribute('aria-activedescendant', 'palette-option-document:doc-1')
  })

  it('walks the list in the order the eye sees it, group by group', async () => {
    dialog()

    await userEvent.type(screen.getByRole('combobox'), 'до')
    const options = screen.getAllByRole('option')
    expect(options.map((option) => option.getAttribute('id'))).toEqual([
      'palette-option-action:upload',
      'palette-option-action:corpus',
      'palette-option-document:doc-1',
    ])

    await userEvent.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}')
    expect(screen.getAllByRole('option')[2]).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{ArrowUp}')
    expect(screen.getAllByRole('option')[1]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('combobox')).toHaveFocus()
  })

  it('moves with the arrows and opens the highlighted item on Enter', async () => {
    const { onPick } = dialog()
    const input = screen.getByRole('combobox')

    await userEvent.keyboard('{ArrowDown}')
    expect(input).toHaveAttribute('aria-activedescendant', 'palette-option-action:upload')

    await userEvent.keyboard('{Enter}')
    expect(onPick).toHaveBeenCalledTimes(1)
    expect(onPick.mock.calls[0]?.[0]).toMatchObject({
      id: 'action:upload',
      target: { to: '/queue' },
    })
  })

  it('closes on Escape and on a click outside the dialog', async () => {
    const { onClose } = dialog()
    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledTimes(1)

    const outside = screen.getByRole('dialog').parentElement
    expect(outside).not.toBeNull()
    await userEvent.click(outside as HTMLElement)
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('has the same close button as the other panels', async () => {
    const { onClose } = dialog()
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть быстрый переход' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('says it is loading instead of claiming there is nothing to find', () => {
    dialog({ documents: [], sessions: [], loading: true })
    expect(screen.getByText('Загружаю…')).toBeInTheDocument()
    expect(screen.queryByText('Ничего не нашлось.')).not.toBeInTheDocument()
  })

  it('does not let a pointer that is merely resting on a row take the cursor', () => {
    // The palette opens under a still pointer; `mouseenter` fires there too, which handed the
    // cursor to whatever row happened to be underneath and let Enter open it.
    dialog()
    const second = screen.getAllByRole('option')[1]
    fireEvent.mouseEnter(second as HTMLElement)
    expect(screen.getByRole('combobox')).toHaveAttribute(
      'aria-activedescendant',
      'palette-option-action:new-chat',
    )

    fireEvent.mouseMove(second as HTMLElement)
    expect(screen.getByRole('combobox')).toHaveAttribute(
      'aria-activedescendant',
      second?.getAttribute('id') ?? '',
    )
  })

  it('tells the caller what was typed, so the index can be asked too', async () => {
    const onQuery = vi.fn()
    dialog({ onQuery })
    await userEvent.type(screen.getByRole('combobox'), 'газ')
    expect(onQuery).toHaveBeenLastCalledWith('газ')
  })

  it('tells two documents with one name apart by the part of the file that differs', () => {
    const twin = (id: string, sourceName: string) =>
      ({ ...DOCUMENTS[0], document_id: id, source_name: sourceName }) as DocumentInfo
    dialog({
      documents: [twin('doc-1', 'prikaz-41.pdf'), twin('doc-2', 'prikaz-42.pdf')],
      sessions: [],
    })
    expect(screen.getByText('…41.pdf')).toBeInTheDocument()
    expect(screen.getByText('…42.pdf')).toBeInTheDocument()
  })

  it('does not call a failed list an empty search', () => {
    // A corpus that never arrived is not a corpus with nothing in it: «Ничего не нашлось»
    // sends the reader looking for another word instead of telling them to retry.
    dialog({ documents: [], sessions: [], failed: true })
    expect(screen.getByText('Список не загрузился.')).toBeInTheDocument()
    expect(screen.queryByText('Ничего не нашлось.')).not.toBeInTheDocument()
  })

  it('tells a reader when a query matches nothing', async () => {
    dialog()
    const input = screen.getByRole('combobox')
    await userEvent.type(input, 'накладная')
    expect(input).not.toHaveAttribute('aria-activedescendant')
    expect(screen.getByText('Ничего не нашлось.')).toBeInTheDocument()
    expect(screen.queryByRole('option')).not.toBeInTheDocument()
  })

  it('ignores Enter while IME composition is active', () => {
    const { onPick } = dialog()
    const input = screen.getByRole('combobox')
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
    expect(onPick).not.toHaveBeenCalled()
  })
})
