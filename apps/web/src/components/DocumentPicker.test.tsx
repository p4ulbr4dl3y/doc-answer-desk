// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { DocumentPicker } from './DocumentPicker'
import type { DocumentOption } from './DocumentPicker'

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

    expect(screen.getByText('prikaz-41.pdf')).toBeInTheDocument()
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
