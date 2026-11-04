// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ScanViewer } from './ScanViewer'

describe('ScanViewer', () => {
  it('takes the focus when it opens, because it covers the page behind it', () => {
    render(<ScanViewer src="/scan.png" alt="Скан страницы" onClose={() => {}} />)

    expect(screen.getByRole('dialog', { name: 'Просмотр скана' })).toHaveFocus()
  })

  it('keeps the whole caption reachable where the header cuts it', () => {
    render(
      <ScanViewer
        src="/scan.png"
        alt="Скан страницы"
        caption="Акт приёма-передачи выполненных работ по договору"
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByText('Акт приёма-передачи выполненных работ по договору')).toHaveAttribute(
      'title',
      'Акт приёма-передачи выполненных работ по договору',
    )
  })
})
