// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { LiveSteps } from './LiveSteps'

describe('LiveSteps', () => {
  it('says what is happening while the turn runs', () => {
    render(<LiveSteps pending />)
    expect(screen.getByText('Ищу в документах…')).toBeInTheDocument()
  })

  it('leaves a finished turn to the answer and its citations', () => {
    const { container } = render(<LiveSteps />)
    expect(container).toBeEmptyDOMElement()
  })
})
