// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PageDoubt } from './PageDoubt'

describe('PageDoubt', () => {
  it('says nothing on a page with nothing to report', () => {
    const { container } = render(<PageDoubt reasons={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('names the reason in the words the report uses', () => {
    render(<PageDoubt reasons={['order']} />)
    expect(screen.getByText('Разметка')).toBeInTheDocument()
    expect(screen.getByText('порядок')).toBeInTheDocument()
  })

  it('keeps the report order when a page carries two reasons', () => {
    render(<PageDoubt reasons={['boxes', 'order']} />)
    expect(screen.getByText('порядок · рамки')).toBeInTheDocument()
  })

  it('marks a corrected page on a page the machine read fine', () => {
    render(<PageDoubt reasons={[]} revision={2} />)
    expect(screen.getByText(/исправлена человеком/)).toBeInTheDocument()
    expect(screen.getByText('2')).toBeInTheDocument()
  })
})
