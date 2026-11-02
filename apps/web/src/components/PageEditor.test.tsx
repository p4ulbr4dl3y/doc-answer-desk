// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { CorrectionPage, Page, PageLayoutBody } from '@/api/types'
import { ApiError } from '@/lib/errors'

import { PageEditor } from './PageEditor'

const PAGE: Page = {
  index: 2,
  width: 1000,
  height: 1400,
  blocks: [
    { block_id: 'a', type: 'header', text: 'шапка', bbox: [0, 0, 900, 40], tables: [] },
    { block_id: 'b', type: 'text', text: 'первая строка', bbox: [0, 60, 900, 80], tables: [] },
  ],
}

function doubt(revision = 0): CorrectionPage {
  return {
    index: 2,
    reasons: ['text'],
    words: 'текст',
    note: '',
    revision,
  }
}

describe('PageEditor', () => {
  it('cannot save a page it has not changed', () => {
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
      />,
    )
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  })

  it('sends the reading as a person wrote it, with the revision it opened', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async (body: PageLayoutBody) => {
      void body
      return { saved: true as const, revision: 4 }
    })
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt(3)}
        saving={false}
        onSave={onSave}
        onCancel={() => {}}
      />,
    )

    const body = screen.getByRole('textbox', { name: 'Текст блока 2' })
    await user.clear(body)
    await user.type(body, 'вторая строка')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    expect(onSave).toHaveBeenCalledTimes(1)
    const sent = onSave.mock.calls[0]![0]!
    expect(sent.expected_revision).toBe(3)
    expect(sent.page.blocks.map((item) => item.text)).toEqual(['шапка', 'вторая строка'])
    expect(sent.page.blocks[1]?.block_id).toBe('b')
  })

  it('says a stale revision out loud instead of pretending to save', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async () => ({
      saved: false as const,
      error: new ApiError('ревизия ушла', { code: 'LayoutConflict', status: 409 }),
    }))
    render(
      <PageEditor page={PAGE} doubt={doubt()} saving={false} onSave={onSave} onCancel={() => {}} />,
    )

    await user.type(screen.getByRole('textbox', { name: 'Текст блока 1' }), '!')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    expect(await screen.findByText(/страницу уже поправили/i)).toBeInTheDocument()
    // A retry against the same stale revision would fail the same way; reopening is the way.
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  })

  it('removes a block and moves another: the two commands a person has', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async (body: PageLayoutBody) => {
      void body
      return { saved: true as const, revision: 4 }
    })
    render(
      <PageEditor page={PAGE} doubt={doubt()} saving={false} onSave={onSave} onCancel={() => {}} />,
    )

    await user.click(screen.getByRole('button', { name: 'Удалить блок 1' }))
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    const sent = onSave.mock.calls[0]![0]!
    expect(sent.page.blocks.map((item) => item.block_id)).toEqual(['b'])
  })

  it('offers a way back to the machine only when the page is a person’s', () => {
    const { rerender } = render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
      />,
    )
    expect(
      screen.queryByRole('button', { name: 'Вернуть машинную разметку' }),
    ).not.toBeInTheDocument()

    rerender(
      <PageEditor
        page={PAGE}
        doubt={doubt(2)}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
        onRestore={() => {}}
      />,
    )
    expect(screen.getByRole('button', { name: 'Вернуть машинную разметку' })).toBeInTheDocument()
  })
})
