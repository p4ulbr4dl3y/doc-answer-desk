// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { DocumentHeader } from './DocumentHeader'

function header(overrides: Partial<Parameters<typeof DocumentHeader>[0]> = {}) {
  return render(
    <DocumentHeader
      title="Устав общества"
      source=""
      subtitle=""
      fromFile={false}
      renaming={false}
      draft=""
      onDraft={() => {}}
      onSaveTitle={() => {}}
      onCancelRename={() => {}}
      renamingPending={false}
      confirmReread={false}
      correctedCount={0}
      onReread={() => {}}
      rereadPending={false}
      onCancelReread={() => {}}
      rereadQueued={false}
      confirmDelete={false}
      onDelete={() => {}}
      deletePending={false}
      onCancelDelete={() => {}}
      {...overrides}
    />,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('DocumentHeader', () => {
  it('keeps the name to three lines and leaves the whole of it in the tooltip', () => {
    header()

    const title = screen.getByRole('heading', { name: 'Устав общества' })
    expect(title).toHaveClass('line-clamp-3')
    expect(title).toHaveAttribute('title', 'Устав общества')
  })

  it('brings the confirmation into view and puts the safe answer under the focus', () => {
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll

    header({ confirmReread: true })

    // The asking button lives in the sticky toolbar: the question it opened must be visible.
    expect(scroll).toHaveBeenCalledWith(expect.objectContaining({ block: 'nearest' }))
    expect(screen.getByRole('button', { name: 'Оставить' })).toHaveFocus()
  })

  it('asks in the same order for a delete', () => {
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll

    header({ confirmDelete: true })

    expect(scroll).toHaveBeenCalledWith(expect.objectContaining({ block: 'nearest' }))
    expect(screen.getByRole('button', { name: 'Отмена' })).toHaveFocus()
  })
})
