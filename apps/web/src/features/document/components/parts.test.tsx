// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PageMark } from './parts'

describe('PageMark', () => {
  it('says how the page was read beside its number, with the reason on hover', () => {
    render(<PageMark index={2} reading={{ index: 2, route: 'vlm', reasons: ['complex_layout'] }} />)

    const reading = screen.getByText('точное чтение')
    expect(reading).toHaveAttribute('data-page-reading', 'vlm')
    expect(reading).toHaveAttribute(
      'title',
      'Страница прочитана точной моделью: на странице таблица или колонки.',
    )
  })

  it('says nothing on a pipeline that reports no reading', () => {
    const { container } = render(<PageMark index={0} />)

    expect(container.querySelector('[data-page-reading]')).toBeNull()
  })
})
