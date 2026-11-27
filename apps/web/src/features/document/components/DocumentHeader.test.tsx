// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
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

  it('offers the thorough reading only where the engine has one', () => {
    Element.prototype.scrollIntoView = vi.fn()

    header({ actions: actions({ confirmReread: true, thoroughOffered: false }) })

    // A pipeline that reads one way only has no choice to show: the question stays as it was.
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.getByRole('button', { name: 'Распознать заново' })).toBeInTheDocument()
  })

  it('leaves the thorough reading off until it is asked for, and names the act by it', () => {
    Element.prototype.scrollIntoView = vi.fn()
    const setThorough = vi.fn()

    const view = header({
      actions: actions({
        confirmReread: true,
        thoroughOffered: true,
        thorough: false,
        setThorough,
      }),
    })
    const box = screen.getByRole('checkbox', { name: /Точной моделью/ })
    expect(box).not.toBeChecked()
    fireEvent.click(box)
    expect(setThorough).toHaveBeenCalledWith(true)

    view.unmount()
    header({ actions: actions({ confirmReread: true, thoroughOffered: true, thorough: true }) })
    // The button says what will happen, so the tick and the act cannot disagree.
    expect(screen.getByRole('button', { name: 'Прочитать точно' })).toBeInTheDocument()
  })

  it('asks in the same order for a delete', () => {
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll

    header({ actions: actions({ confirmDelete: true }) })

    expect(scroll).toHaveBeenCalledWith(expect.objectContaining({ block: 'nearest' }))
    expect(screen.getByRole('button', { name: 'Отмена' })).toHaveFocus()
  })
})
