// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { DocumentHeader } from './DocumentHeader'

/** The hook's state, reduced to the parts a head paints: the test drives it by hand. */
function actions(overrides: Record<string, unknown> = {}) {
  return {
    renaming: false,
    setRenaming: () => {},
    draft: '',
    setDraft: () => {},
    startRename: () => {},
    saveTitle: () => {},
    confirmDelete: false,
    setConfirmDelete: () => {},
    deleteDocument: () => {},
    deleting: false,
    renamingPending: false,
    confirmReread: false,
    setConfirmReread: () => {},
    readDocumentAgain: () => {},
    rereadQueued: false,
    rereadingDocument: false,
    ...overrides,
  } as unknown as Parameters<typeof DocumentHeader>[0]['actions']
}

function header(overrides: Partial<Parameters<typeof DocumentHeader>[0]> = {}) {
  return render(
    <DocumentHeader
      title="Устав общества"
      source=""
      subtitle=""
      fromFile={false}
      correctedCount={0}
      actions={actions()}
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

    header({ actions: actions({ confirmReread: true }) })

    // The asking button lives in the sticky toolbar: the question it opened must be visible.
    expect(scroll).toHaveBeenCalledWith(expect.objectContaining({ block: 'nearest' }))
    expect(screen.getByRole('button', { name: 'Оставить' })).toHaveFocus()
  })

  it('asks in the same order for a delete', () => {
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll

    header({ actions: actions({ confirmDelete: true }) })

    expect(scroll).toHaveBeenCalledWith(expect.objectContaining({ block: 'nearest' }))
    expect(screen.getByRole('button', { name: 'Отмена' })).toHaveFocus()
  })
})
