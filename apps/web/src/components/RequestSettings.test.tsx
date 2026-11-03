// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import type { ChatSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'

import { RequestSettings } from './RequestSettings'

/** A panel that keeps its own state, the way the composer does. */
function Panel({
  initial = {},
  hasDocuments = true,
  onChange = vi.fn(),
}: {
  initial?: ChatSearch
  hasDocuments?: boolean
  onChange?: (patch: ChatSearch) => void
}) {
  const [value, setValue] = useState<ChatSearch>(initial)
  return (
    <RequestSettings
      value={value}
      hasDocuments={hasDocuments}
      onChange={(patch) => {
        setValue((current) => ({ ...current, ...patch }))
        onChange(patch)
      }}
    />
  )
}

// jsdom has no layout, so the widget cannot scroll its own list into view.
beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn()
})

function combobox(index = 0) {
  return screen.getAllByRole('combobox')[index]!
}

describe('RequestSettings', () => {
  it('shows both knobs without asking for a second click', () => {
    // The popover was opened to reach these; a disclosure inside it hid the only content
    // it had. No `<details>`, no summary, two labelled lines.
    const { container } = render(<Panel />)

    expect(container.querySelector('details')).toBeNull()
    expect(screen.getByText('Фрагментов в ответе')).toBeInTheDocument()
    expect(screen.getByText('Из одного документа')).toBeInTheDocument()
    expect(screen.getAllByRole('combobox')).toHaveLength(2)
  })

  it('names the section in the interface’s own label style', () => {
    render(<Panel />)
    expect(screen.getByText('Поиск')).toHaveClass('rule-label')
  })

  it('starts at the pipeline defaults', () => {
    render(<Panel />)
    expect(combobox(0)).toHaveTextContent(String(DEFAULT_SEARCH_K))
    expect(combobox(1)).toHaveTextContent('любое')
    // Nothing is changed, so there is nothing to undo.
    expect(screen.queryByRole('button', { name: 'Сбросить' })).toBeNull()
  })

  it('reports a narrower answer as a number, not as a whole request', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Panel onChange={onChange} />)

    await user.click(combobox(0))
    await user.click(screen.getByRole('option', { name: '50' }))

    expect(onChange).toHaveBeenCalledWith({ k: 50 })
    expect(combobox(0)).toHaveTextContent('50')
  })

  it('reports a per-document cap and clears it back to the default', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Panel onChange={onChange} />)

    await user.click(combobox(1))
    await user.click(screen.getByRole('option', { name: '2' }))
    expect(onChange).toHaveBeenCalledWith({ max_per_document: 2 })

    await user.click(combobox(1))
    await user.click(screen.getByRole('option', { name: 'любое' }))
    expect(onChange).toHaveBeenLastCalledWith({ max_per_document: undefined })
  })

  it('offers to undo a change, and only then', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Panel onChange={onChange} />)

    await user.click(combobox(0))
    await user.click(screen.getByRole('option', { name: '20' }))
    await user.click(screen.getByRole('button', { name: 'Сбросить' }))

    expect(onChange).toHaveBeenLastCalledWith({
      strict: undefined,
      k: undefined,
      max_per_document: undefined,
    })
    expect(combobox(0)).toHaveTextContent(String(DEFAULT_SEARCH_K))
    expect(screen.queryByRole('button', { name: 'Сбросить' })).toBeNull()
  })

  it('counts a loosened scope as a change', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Panel onChange={onChange} initial={{ strict: false }} />)

    expect(screen.getByRole('button', { name: 'Сбросить' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Сбросить' }))
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ strict: undefined }))
  })

  it('disables the scope box without documents and says why', () => {
    render(<Panel hasDocuments={false} />)
    expect(screen.getByRole('checkbox')).toBeDisabled()
    expect(screen.getByText('Доступно, когда выбраны документы.')).toBeInTheDocument()
  })

  it('drops the scope row where there is no document scope at all', () => {
    render(
      <RequestSettings value={{}} hasDocuments={false} onChange={vi.fn()} showStrict={false} />,
    )
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.getByText('Фрагментов в ответе')).toBeInTheDocument()
  })
})
