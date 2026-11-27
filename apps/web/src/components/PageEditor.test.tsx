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
    {
      block_id: 'a',
      kind: 'heading',
      tight: false,
      type: 'header',
      text: 'шапка',
      text_plain: 'шапка',
      bbox: [0, 0, 900, 40],
      tables: [],
    },
    {
      block_id: 'b',
      kind: 'paragraph',
      tight: false,
      type: 'text',
      text: 'первая строка',
      text_plain: 'первая строка',
      bbox: [0, 60, 900, 80],
      tables: [],
    },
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
    // The editor talks about the page, not about chunks or indexing.
    expect(screen.queryByText(/чанк|индексац/i)).not.toBeInTheDocument()
  })

  it('sends the reading as a person wrote it, with the revision it opened', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async (body: PageLayoutBody) => {
      void body
      return { saved: true as const, revision: 4 }
    })
    const { rerender } = render(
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
    // The parent renders the page the server confirmed; the editor then announces the outcome
    // instead of leaving it to be found somewhere below the buttons.
    rerender(
      <PageEditor
        page={{
          ...PAGE,
          blocks: [PAGE.blocks[0]!, { ...PAGE.blocks[1]!, text: 'вторая строка' }],
        }}
        doubt={doubt(3)}
        saving={false}
        onSave={onSave}
        onCancel={() => {}}
      />,
    )
    expect(await screen.findByRole('status')).toHaveTextContent('Сохранено · ревизия 4')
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
    expect(screen.getByRole('alert')).toHaveTextContent(/страницу уже поправили/i)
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

  it('says why a save failed when the reason is not a conflict', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async () => ({
      saved: false as const,
      error: new ApiError('страница пустая', { code: 'LayoutInvalid', status: 400 }),
    }))
    render(
      <PageEditor page={PAGE} doubt={doubt()} saving={false} onSave={onSave} onCancel={() => {}} />,
    )

    await user.type(screen.getByRole('textbox', { name: 'Текст блока 1' }), '!')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    // A button that does nothing when the server refuses is a button that does not work:
    // every outcome has a sentence, and it is the app's own sentence for this kind of error —
    // `LayoutInvalid` says what the server refused, not "something did not work".
    expect(await screen.findByText('Не сохранено')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Не сохранено')
    expect(
      screen.getByText('Правка не сохранена: сервер не принял разметку страницы.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeEnabled()
  })

  it('lets a stale page be read again instead of closing into the same refusal', async () => {
    const user = userEvent.setup()
    const onReload = vi.fn()
    const onSave = vi.fn(async () => ({
      saved: false as const,
      error: new ApiError('ревизия ушла', { code: 'LayoutConflict', status: 409 }),
    }))
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={onSave}
        onCancel={() => {}}
        onReload={onReload}
      />,
    )

    await user.type(screen.getByRole('textbox', { name: 'Текст блока 1' }), '!')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))
    await user.click(await screen.findByRole('button', { name: 'Перечитать страницу' }))

    expect(onReload).toHaveBeenCalledTimes(1)
  })

  it('asks before throwing a person’s page away', async () => {
    const user = userEvent.setup()
    const onRestore = vi.fn()
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt(2)}
        saving={false}
        onSave={async () => ({ saved: true, revision: 3 })}
        onCancel={() => {}}
        onRestore={onRestore}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Вернуть машинную разметку' }))
    // One tap asks, it does not undo: the page was a person's work.
    expect(onRestore).not.toHaveBeenCalled()
    expect(screen.getByText('Правка страницы исчезнет.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Вернуть' }))
    expect(onRestore).toHaveBeenCalledTimes(1)
  })

  it('lets an emptied page get a block back', async () => {
    const user = userEvent.setup()
    const onSave = vi.fn(async (body: PageLayoutBody) => {
      void body
      return { saved: true as const, revision: 1 }
    })
    render(
      <PageEditor
        page={{ ...PAGE, blocks: [] }}
        doubt={doubt()}
        saving={false}
        onSave={onSave}
        onCancel={() => {}}
      />,
    )

    expect(screen.getByText(/не осталось блоков/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Добавить блок' }))
    await user.type(screen.getByRole('textbox', { name: 'Текст блока 1' }), 'вернули строку')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    const sent = onSave.mock.calls[0]![0]!
    expect(sent.page.blocks.map((item) => item.text)).toEqual(['вернули строку'])
  })
})

describe('PageEditor · reading a page again', () => {
  it('offers the engine while the page is still the machine’s own reading', () => {
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
        onReread={async () => {}}
      />,
    )
    expect(screen.getByRole('button', { name: 'Распознать заново' })).toBeInTheDocument()
  })

  it('hides it on a page a person already corrected', () => {
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt(2)}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
        onReread={async () => {}}
        onRestore={async () => {}}
      />,
    )
    // The server refuses to re-read a corrected page; the screen must not offer what it
    // refuses, and the way through is the button that is there instead.
    expect(screen.queryByRole('button', { name: 'Распознать заново' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Вернуть машинную разметку' })).toBeInTheDocument()
  })

  it('waits for the draft to be saved or dropped before replacing it', async () => {
    const user = userEvent.setup()
    const onReread = vi.fn(async () => {})
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
        onReread={onReread}
      />,
    )
    await user.type(screen.getByRole('textbox', { name: 'Текст блока 1' }), '!')

    // A re-read replaces the page under the draft: offering it here would throw away typing
    // the person has not decided to keep.
    expect(screen.queryByRole('button', { name: 'Распознать заново' })).not.toBeInTheDocument()
    expect(onReread).not.toHaveBeenCalled()
  })

  it('closes on the new reading, because the draft it held is the old one', async () => {
    const user = userEvent.setup()
    const onReread = vi.fn(async () => {})
    const onCancel = vi.fn()
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={onCancel}
        onReread={onReread}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Распознать заново' }))

    expect(onReread).toHaveBeenCalledTimes(1)
    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('says the page was not read when the engine fails', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    render(
      <PageEditor
        page={PAGE}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={onCancel}
        onReread={async () => {
          throw new ApiError('движок недоступен', { code: 'TransientError', status: 503 })
        }}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Распознать заново' }))

    // Nothing was written, so the headline is not «Не сохранено»: it says what failed.
    expect(await screen.findByText('Не прочитано')).toBeInTheDocument()
    expect(onCancel).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Распознать заново' })).toBeEnabled()
  })
})

/** A block the parser read as a table: one row of two cells, and the markup it came from. */
const TABLE_PAGE: Page = {
  index: 0,
  width: 1000,
  height: 1400,
  blocks: [
    {
      block_id: 't',
      kind: 'table',
      tight: false,
      type: 'table',
      text: '<table><tr><td>Аренда</td><td>120 000</td></tr></table>',
      text_plain: 'Аренда 120 000',
      bbox: null,
      tables: [
        {
          has_header: false,
          column_aligns: [],
          column_kinds: [],
          total_rows: [],
          slack_column: null,
          rows: [
            {
              cells: [
                { text: 'Аренда', colspan: 1, rowspan: 1, header: false, numeric: false },
                { text: '120 000', colspan: 1, rowspan: 1, header: false, numeric: false },
              ],
            },
          ],
        },
      ],
    },
  ],
}

describe('PageEditor, a table block', () => {
  it('corrects the table as a table, and sends the markup the server parses back', async () => {
    // The screen used to open this block as `<table><tr><td>120 000` and ask the person to
    // type inside a tag; the server rebuilds `tables` by parsing that markup, so the two
    // halves of the block have to be written together (ADR-0106).
    const user = userEvent.setup()
    const onSave = vi.fn(async (body: PageLayoutBody) => {
      void body
      return { saved: true as const, revision: 4 }
    })
    render(
      <PageEditor
        page={TABLE_PAGE}
        doubt={doubt()}
        saving={false}
        onSave={onSave}
        onCancel={() => {}}
      />,
    )

    expect(document.querySelector('[data-table-editor]')).toBeInTheDocument()
    const value = screen.getByRole('textbox', { name: 'Таблица блока 1: строка 1, столбец 2' })
    await user.clear(value)
    await user.type(value, '150 000')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    const sent = onSave.mock.calls[0]![0]!
    expect(sent.page.blocks[0]?.text).toBe(
      '<table><tr><td>Аренда</td><td>150 000</td></tr></table>',
    )
    expect(sent.page.blocks[0]?.tables[0]?.rows[0]?.cells[1]?.text).toBe('150 000')
  })

  it('says a table block holds no table instead of opening it as prose', () => {
    // The block is named `table` and its markup did not parse: it used to open as ordinary
    // text, with no sign that a table had been lost on the way in.
    render(
      <PageEditor
        page={{ ...TABLE_PAGE, blocks: [{ ...TABLE_PAGE.blocks[0]!, tables: [] }] }}
        doubt={doubt()}
        saving={false}
        onSave={async () => ({ saved: true, revision: 1 })}
        onCancel={() => {}}
      />,
    )

    expect(document.querySelector('[data-layout-table-lost]')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Текст блока 1' })).toBeInTheDocument()
  })
})
