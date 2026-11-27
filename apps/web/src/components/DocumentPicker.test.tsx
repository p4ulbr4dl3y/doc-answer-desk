// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DocumentPicker } from './DocumentPicker'
import type { DocumentOption } from './DocumentPicker'

/** What the index answered: the picker only reads this, so a test can hand it any state. */
const { searchState } = vi.hoisted(() => ({
  searchState: {
    current: {} as {
      data?: { documents: unknown[]; total: number }
      isPending?: boolean
      isFetching?: boolean
      isError?: boolean
    },
  },
}))
vi.mock('@/api/queries', () => ({ useDocumentSearch: () => searchState.current }))

const OPTIONS: DocumentOption[] = [
  { id: 'd1', name: 'ПРИКАЗЫВАЮ:', meta: 'prikaz-41.pdf' },
  { id: 'd2', name: 'ПРИКАЗЫВАЮ:', meta: 'prikaz-42.pdf' },
  { id: 'd3', name: 'ЗАКЛЮЧЕНИЕ' },
]

function picker(props: Partial<Parameters<typeof DocumentPicker>[0]> = {}) {
  const onPick = vi.fn()
  const onClose = vi.fn()
  render(<DocumentPicker options={OPTIONS} onPick={onPick} onClose={onClose} {...props} />)
  return { onPick, onClose }
}

beforeEach(() => {
  // jsdom has no layout, so there is nothing to scroll into view.
  Element.prototype.scrollIntoView = vi.fn()
  searchState.current = { isPending: false, isFetching: false, isError: false }
})

describe('DocumentPicker', () => {
  it('attaches nothing on a stray Enter', async () => {
    const user = userEvent.setup()
    const { onPick } = picker()

    await user.click(screen.getByRole('combobox'))
    await user.keyboard('{Enter}')

    expect(onPick).not.toHaveBeenCalled()
    // Nothing carries the cursor until the reader moves it.
    const options = screen.getAllByRole('option')
    expect(options.every((option) => option.getAttribute('aria-selected') === 'false')).toBe(true)
  })

  it('takes the first match once a query has narrowed the list', async () => {
    const user = userEvent.setup()
    const { onPick } = picker()

    await user.type(screen.getByRole('combobox'), 'закл')
    await user.keyboard('{Enter}')

    expect(onPick).toHaveBeenCalledWith('d3')
  })

  it('leaves the file whole when its twin is not on screen to share it with', async () => {
    const user = userEvent.setup()
    picker()

    await user.type(screen.getByRole('combobox'), 'prikaz-41')

    // One row, nothing to compare against: the `…` would promise a shared part that is not
    // on screen, and the reader still wants the whole name.
    expect(screen.getByRole('option')).toHaveTextContent('prikaz-41.pdf')
  })

  it('finds a document by its file name and shows that file name', async () => {
    const user = userEvent.setup()
    picker()

    await user.type(screen.getByRole('combobox'), 'prikaz-42')

    const options = screen.getAllByRole('option')
    expect(options).toHaveLength(1)
    // The title says nothing the query said, so the row prints the line that answered.
    expect(options[0]).toHaveTextContent('prikaz-42.pdf')
  })

  it('does not print a file name no query asked for', async () => {
    const user = userEvent.setup()
    picker({ options: [{ id: 'd9', name: 'ЗАКЛЮЧЕНИЕ', meta: 'zakl.pdf' }] })

    await user.type(screen.getByRole('combobox'), 'закл')

    expect(screen.getByRole('option')).not.toHaveTextContent('zakl.pdf')
  })

  it('says an attached document is attached when the file name finds it', async () => {
    const user = userEvent.setup()
    picker({
      options: [],
      attached: [{ id: 'a1', name: 'ПРИКАЗЫВАЮ:', meta: 'prikaz-41.pdf' }],
    })

    await user.type(screen.getByRole('combobox'), 'prikaz-41')

    expect(screen.getByText('«ПРИКАЗЫВАЮ:» уже в вопросе.')).toBeInTheDocument()
  })

  it('lands the cursor on the first row when the arrows are pressed', async () => {
    const user = userEvent.setup()
    picker()

    screen.getByRole('combobox').focus()
    await user.keyboard('{ArrowDown}')

    const first = screen.getAllByRole('option')[0]
    expect(first).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('combobox')).toHaveAttribute('aria-activedescendant', first?.id)
  })

  it('prints the file only where two documents share a name', () => {
    picker()

    // The two twins differ in two characters; the rest of the file name is the same key
    // printed twice, so only the difference is printed.
    expect(screen.getByText('…41.pdf')).toBeInTheDocument()
    expect(screen.getByText('…42.pdf')).toBeInTheDocument()
    // "ЗАКЛЮЧЕНИЕ" is unique, so its source would be the ingest key repeated.
    expect(screen.queryByText('zakl.pdf')).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: /ЗАКЛЮЧЕНИЕ/ })).toHaveAttribute(
      'title',
      'ЗАКЛЮЧЕНИЕ',
    )
  })

  it('says a document is already in the question instead of denying it exists', async () => {
    const user = userEvent.setup()
    picker({ options: [OPTIONS[2]!], attached: [OPTIONS[0]!] })

    await user.type(screen.getByRole('combobox'), 'приказ')

    expect(screen.getByText('«ПРИКАЗЫВАЮ:» уже в вопросе.')).toBeInTheDocument()
  })

  it('shows a whole corpus page without hiding anything', () => {
    const page = Array.from({ length: 200 }, (_, index) => ({
      id: `doc-${index}`,
      name: `Документ ${index}`,
    }))
    picker({ options: page })

    expect(screen.getAllByRole('option')).toHaveLength(200)
    // Nothing was cut, so the line that explains a cut is not printed.
    expect(screen.queryByText(/уточните название/)).not.toBeInTheDocument()
  })

  it('counts what it hid once the corpus outgrows a page', () => {
    const many = Array.from({ length: 250 }, (_, index) => ({
      id: `doc-${index}`,
      name: `Документ ${index}`,
    }))
    picker({ options: many })

    // The number is the point: it turns "narrow it down" into a requirement.
    expect(screen.getByText('Первые 200 из 250 — уточните название.')).toBeInTheDocument()
    expect(screen.getAllByRole('option')).toHaveLength(200)
  })
})

describe('DocumentPicker over the index', () => {
  it('finds a document the loaded page never held', async () => {
    const user = userEvent.setup()
    searchState.current = {
      data: {
        documents: [
          { document_id: 'far', title: 'ДАЛЁКИЙ ДОКУМЕНТ', display_name: 'ДАЛЁКИЙ ДОКУМЕНТ' },
        ],
        total: 1,
      },
      isPending: false,
      isFetching: false,
    }
    picker({ options: [], searchable: true })

    await user.type(screen.getByRole('combobox'), 'далёк')

    expect(screen.getByRole('option')).toHaveTextContent('ДАЛЁКИЙ ДОКУМЕНТ')
  })

  it('asks the corpus instead of denying a document that is on its way', async () => {
    const user = userEvent.setup()
    searchState.current = { isPending: true, isFetching: true }
    picker({ options: [], searchable: true })

    await user.type(screen.getByRole('combobox'), 'прик')

    expect(screen.getByText('Ищем по всему корпусу…')).toBeInTheDocument()
  })

  it('says when the index did not answer instead of calling the corpus empty', async () => {
    const user = userEvent.setup()
    searchState.current = { isError: true, isPending: false, isFetching: false }
    picker({ options: [], searchable: true })

    await user.type(screen.getByRole('combobox'), 'прик')

    expect(
      screen.getByText('Индекс не ответил. Видны только загруженные документы.'),
    ).toBeInTheDocument()
  })

  it('counts the whole corpus, not the page it holds', async () => {
    const user = userEvent.setup()
    searchState.current = {
      data: { documents: [], total: 12 },
      isPending: false,
      isFetching: false,
    }
    picker({ options: [{ id: 'd3', name: 'ЗАКЛЮЧЕНИЕ' }], searchable: true })

    await user.type(screen.getByRole('combobox'), 'закл')

    expect(screen.getByText('Первые 1 из 12 — уточните название.')).toBeInTheDocument()
  })

  it('never asks the index for a picker that already holds the whole corpus', async () => {
    const user = userEvent.setup()
    picker({ options: [{ id: 'd3', name: 'ЗАКЛЮЧЕНИЕ' }] })

    await user.type(screen.getByRole('combobox'), 'закл')

    expect(screen.getByRole('option')).toHaveTextContent('ЗАКЛЮЧЕНИЕ')
    expect(screen.queryByText(/корпусу|Индекс/)).not.toBeInTheDocument()
  })
})
