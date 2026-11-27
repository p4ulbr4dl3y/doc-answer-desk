// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { PanelErrorBoundary } from './PanelErrorBoundary'

function Broken({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) throw new Error('Сломанный фрагмент')
  return <p>Нормальное содержимое</p>
}

describe('PanelErrorBoundary', () => {
  it('catches a child crash in place and retries cleanly', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    let fail = true
    const { rerender } = render(
      <PanelErrorBoundary title="Не удалось показать источник" resetKey="a">
        <Broken shouldThrow={fail} />
      </PanelErrorBoundary>,
    )

    expect(screen.getByRole('alert')).toHaveTextContent('Не удалось показать источник')
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Не удалось выполнить действие. Попробуйте ещё раз.',
    )

    fail = false
    rerender(
      <PanelErrorBoundary title="Не удалось показать источник" resetKey="a">
        <Broken shouldThrow={fail} />
      </PanelErrorBoundary>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(screen.getByText('Нормальное содержимое')).toBeVisible()
    spy.mockRestore()
  })

  it('resets automatically when resetKey changes', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const { rerender } = render(
      <PanelErrorBoundary resetKey="first">
        <Broken shouldThrow={true} />
      </PanelErrorBoundary>,
    )

    expect(screen.getByRole('alert')).toBeVisible()

    rerender(
      <PanelErrorBoundary resetKey="second">
        <Broken shouldThrow={false} />
      </PanelErrorBoundary>,
    )
    expect(screen.getByText('Нормальное содержимое')).toBeVisible()
    spy.mockRestore()
  })
})
