// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { Confirm } from '@/components/Confirm'

describe('the confirmation', () => {
  it('puts the safe choice first, focused, and the act last', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    const onConfirm = vi.fn()
    render(
      <Confirm
        question="Удалить документ?"
        confirmLabel="Удалить"
        onCancel={onCancel}
        onConfirm={onConfirm}
      />,
    )

    const cancel = screen.getByRole('button', { name: 'Отмена' })
    const act = screen.getByRole('button', { name: 'Удалить' })
    expect(cancel).toHaveFocus()
    // The safe control comes before the act in the reading order, not after it.
    expect(cancel.compareDocumentPosition(act) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    await user.click(act)
    expect(onConfirm).toHaveBeenCalled()
    await user.click(cancel)
    expect(onCancel).toHaveBeenCalled()
  })

  it('says "без возврата" only when the act cannot be undone', () => {
    const { rerender } = render(
      <Confirm
        question="Удалить документ?"
        confirmLabel="Удалить"
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />,
    )
    expect(screen.getByText('без возврата')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Удалить' }).className).toContain('bg-rust-fill')

    rerender(
      <Confirm
        question="Сменить секрет?"
        confirmLabel="Сменить"
        tone="primary"
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />,
    )
    expect(screen.queryByText('без возврата')).toBeNull()
    expect(screen.getByRole('button', { name: 'Сменить' }).className).toContain('bg-ink')
  })

  it('does not repeat the warning the caller already wrote', () => {
    render(
      <Confirm
        question="Удалить N без возврата?"
        confirmLabel="Удалить"
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />,
    )
    expect(screen.getAllByText(/без возврата/i)).toHaveLength(1)
  })
})
