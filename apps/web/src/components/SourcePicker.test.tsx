// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { SourcePicker, type SourceRow } from '@/components/SourcePicker'

const row = (uri: string, label: string): SourceRow => ({
  uri,
  label,
  documentId: '',
  state: 'new',
})

function open(rows: SourceRow[], onToggle = vi.fn()) {
  render(
    <SourcePicker
      rows={rows}
      selected={rows.map((item) => item.uri)}
      onToggle={onToggle}
      onAll={vi.fn()}
      onDismiss={vi.fn()}
      onAccept={vi.fn()}
      pending={false}
    />,
  )
  return onToggle
}

describe('the folder list', () => {
  it('prints no address while names tell the files apart', () => {
    open([row('contracts/a.pdf', 'a.pdf'), row('scans/b.pdf', 'b.pdf')])

    expect(screen.getByRole('checkbox', { name: 'a.pdf, новый' })).toBeInTheDocument()
    expect(screen.queryByText('contracts/a.pdf')).not.toBeInTheDocument()
  })

  it('prints the address under two files that share a name, and ticks the one named', async () => {
    const user = userEvent.setup()
    const onToggle = open([
      row('contracts/note.txt', 'note.txt'),
      row('scans/note.txt', 'note.txt'),
      row('scans/b.pdf', 'b.pdf'),
    ])

    expect(screen.getByText('contracts/note.txt')).toBeInTheDocument()
    expect(screen.getByText('scans/note.txt')).toBeInTheDocument()
    expect(screen.queryByText('scans/b.pdf')).not.toBeInTheDocument()

    await user.click(screen.getByRole('checkbox', { name: 'note.txt, scans/note.txt, новый' }))
    expect(onToggle).toHaveBeenCalledWith('scans/note.txt')
  })

  it('keeps the address on a twin the search left alone', async () => {
    const user = userEvent.setup()
    open([row('contracts/note.txt', 'note.txt'), row('scans/note.txt', 'note.txt')])

    await user.type(screen.getByRole('searchbox'), 'scans')

    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    expect(screen.getByText('scans/note.txt')).toBeInTheDocument()
  })
})
