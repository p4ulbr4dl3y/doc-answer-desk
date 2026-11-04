// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { OutlinePanel } from './Outline'

/** A controlled panel: the filter lives above the list, as it does in the document. */
function FilteredPanel() {
  const [filter, setFilter] = useState('')
  return (
    <OutlinePanel
      items={[]}
      current={null}
      breakSize={0}
      filter={filter}
      onFilter={setFilter}
      showFilter
      onJump={vi.fn()}
    />
  )
}

describe('the contents panel', () => {
  it('says so when the filter leaves nothing, instead of showing an empty box', () => {
    render(
      <OutlinePanel
        items={[]}
        current={null}
        breakSize={0}
        filter="которого нет"
        onFilter={vi.fn()}
        showFilter
        onJump={vi.fn()}
      />,
    )

    expect(screen.getByText('Ничего не нашлось.')).toBeInTheDocument()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('keeps the field and the filter in step', async () => {
    const user = userEvent.setup()
    render(<FilteredPanel />)

    await user.type(screen.getByRole('searchbox', { name: 'Найти раздел' }), 'лес')
    expect(screen.getByRole('searchbox', { name: 'Найти раздел' })).toHaveValue('лес')
  })

  it('jumps by the id of the row that was read', async () => {
    const user = userEvent.setup()
    const onJump = vi.fn()
    render(
      <OutlinePanel
        items={[
          { id: 'h1', text: 'Лесные насаждения', page: 0, size: 20 },
          { id: 'h2', text: 'Водные объекты', page: 3, size: 18 },
        ]}
        current="h1"
        breakSize={19}
        filter=""
        onFilter={vi.fn()}
        showFilter={false}
        onJump={onJump}
      />,
    )

    expect(screen.queryByRole('searchbox')).toBeNull()
    await user.click(screen.getByRole('button', { name: /Водные объекты/ }))
    expect(onJump).toHaveBeenCalledWith('h2')
  })
})
