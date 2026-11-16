// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { CorrectionPage, Page } from '@/api/types'

import { PageCorrection } from './PageCorrection'

const PAGE: Page = {
  index: 2,
  width: 1000,
  height: 1400,
  blocks: [
    {
      block_id: 'a',
      kind: 'paragraph',
      tight: false,
      type: 'text',
      text: 'строка',
      text_plain: 'строка',
      bbox: [0, 0, 900, 40],
      tables: [],
    },
  ],
}

function row(revision = 0): CorrectionPage {
  return { index: 2, reasons: ['text'], words: 'текст', note: '', revision }
}

function page(overrides: Partial<React.ComponentProps<typeof PageCorrection>> = {}) {
  return (
    <PageCorrection
      page={PAGE}
      row={row()}
      allowed
      editing={false}
      saving={false}
      restoring={false}
      onEdit={() => {}}
      onSave={async () => ({ saved: true, revision: 1 })}
      onCancel={() => {}}
      onReload={() => {}}
      onRestore={undefined}
      {...overrides}
    >
      <p>текст страницы</p>
    </PageCorrection>
  )
}

describe('PageCorrection', () => {
  it('reads the page and offers the way in', () => {
    render(page())
    expect(screen.getByText('текст страницы')).toBeDefined()
    expect(screen.getByRole('button', { name: 'Правка страницы 3' })).toBeDefined()
  })

  it('offers nothing without the scope to write', () => {
    render(page({ allowed: false }))
    expect(screen.queryByRole('button', { name: 'Правка страницы 3' })).toBeNull()
    expect(screen.getByText('текст страницы')).toBeDefined()
  })

  it('keeps the door on a page the report calls clean', () => {
    // The report names doubtful pages; it is not the permission to correct one. On a corpus
    // where the report names none, a reader who found a wrong word still needs a way in.
    render(page({ row: undefined }))
    expect(screen.getByRole('button', { name: 'Правка страницы 3' })).toBeDefined()
  })

  it('speaks quietly on a clean page and plainly on a doubted one', () => {
    const { unmount } = render(page({ row: undefined }))
    // Quiet: out of the way until the reader aims at the page (or the keyboard reaches it).
    expect(screen.getByRole('button', { name: 'Правка страницы 3' }).className).toMatch(
      /hoverable:opacity-0/,
    )
    unmount()

    render(page())
    expect(screen.getByRole('button', { name: 'Правка страницы 3' }).className).not.toMatch(
      /hoverable:opacity-0/,
    )
  })

  it('lets a page the report cannot name be typed anyway', () => {
    // A scan the OCR read as empty has no doubt to report and still needs a way in.
    render(page({ row: undefined, canEditWithoutRow: true }))
    expect(screen.getByRole('button', { name: 'Правка страницы 3' })).toBeDefined()
  })

  it('steps the doubt aside while the editor is open', () => {
    render(page({ editing: true }))
    expect(screen.queryByText('текст страницы')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Правка страницы 3' })).toBeNull()
    expect(screen.getByRole('textbox')).toBeDefined()
  })

  it('reports the edit it was asked for', async () => {
    const onEdit = vi.fn()
    render(page({ onEdit }))
    await userEvent.click(screen.getByRole('button', { name: 'Правка страницы 3' }))
    expect(onEdit).toHaveBeenCalledOnce()
  })
})
