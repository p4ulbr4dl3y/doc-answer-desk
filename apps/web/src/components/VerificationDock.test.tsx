// @vitest-environment jsdom
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Citation } from '@/api/types'
import { citationKey } from '@/lib/citation'

import type { DocumentRef } from './Answer'
import { VerificationDock } from './VerificationDock'
import type { SourceMeta } from './VerificationDock'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  Link: ({ children, ...rest }: { children: React.ReactNode }) => (
    <a href="/corpus" {...rest}>
      {children}
    </a>
  ),
}))

const copyText = vi.hoisted(() => vi.fn(async () => true))
vi.mock('@/lib/clipboard', () => ({ copyText }))

function citation(overrides: Partial<Citation> = {}): Citation {
  return {
    chunk_id: 'chunk-1',
    document_id: 'doc-1',
    page_from: 4,
    page_to: 6,
    snippet:
      'Общественные объединения равны перед законом. Никто не может быть принуждён к вступлению в какое-либо объединение.',
    source: 'upload',
    block_ids: [],
    ...overrides,
  } as Citation
}

const DOCUMENTS = new Map<string, DocumentRef>([
  ['doc-1', { title: 'КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ', missing: false, pages: 20 }],
])

function meta(
  number = 2,
  question = 'что сказано про объединения',
  claim?: string,
): Map<string, SourceMeta> {
  return new Map([
    [citationKey(citation()), claim ? { number, question, claim } : { number, question }],
  ])
}

function dock(props: Partial<Parameters<typeof VerificationDock>[0]> = {}) {
  const onActivate = vi.fn()
  const onClose = vi.fn()
  const onCloseAll = vi.fn()
  render(
    <VerificationDock
      open={[citation()]}
      activeKey={citationKey(citation())}
      documents={DOCUMENTS}
      sources={meta()}
      onActivate={onActivate}
      onClose={onClose}
      onCloseAll={onCloseAll}
      {...props}
    />,
  )
  return { onActivate, onClose, onCloseAll }
}

beforeEach(() => {
  copyText.mockClear()
  navigate.mockClear()
})

describe('VerificationDock', () => {
  it('keeps the two ways out of the passage out of the scroller', () => {
    // A long passage scrolls inside the panel; its footer must not scroll with it, or a
    // reader who has just read the last line has to hunt for the copy button.
    dock()
    const copy = screen.getByRole('button', { name: /Скопировать фрагмент/ })
    const link = screen.getByRole('link', { name: /Открыть страницу/ })

    expect(copy.closest('[class*="overflow-y-auto"]')).toBeNull()
    expect(link.closest('[class*="overflow-y-auto"]')).toBeNull()
    // The passage still has its own scroll box, and that box is not the whole panel.
    expect(document.querySelector('[class*="overflow-y-auto"]')).not.toBeNull()
  })

  it('prints the number the answer gave the source, not the tab count', () => {
    dock({ sources: meta(2) })
    expect(screen.getByText('2')).toBeInTheDocument()
    expect(screen.getByText(/стр\. 5–7/)).toBeInTheDocument()
  })

  it('takes the focus when it opens, so a keyboard reader is already reading it', () => {
    dock()
    expect(screen.getByRole('complementary', { name: 'Проверка источников' })).toHaveFocus()
  })

  it('marks the words the answer took from the page, not the words of the question', () => {
    dock({
      sources: meta(
        1,
        'о чём конституция',
        'Никто не может быть принуждён к вступлению в объединение против своей воли',
      ),
    })
    const marks = screen.getAllByText(/объединени/i).filter((node) => node.tagName === 'MARK')
    expect(marks.length).toBeGreaterThan(0)
  })

  it('says so when the claim and the fragment share no word', () => {
    dock({
      sources: meta(1, 'о чём конституция', 'Государство обязано платить налоги немедленно'),
    })
    expect(screen.getByText(/Совпадений по словам нет/)).toBeInTheDocument()
    // The passage is still there to be read - unmarked, because nothing in it was borrowed.
    expect(document.querySelectorAll('blockquote mark')).toHaveLength(0)
  })

  it('admits a trimmed fragment instead of calling it wordless', () => {
    // A window cut around the citing sentence carries an ellipsis on the side it lost: the
    // words of the claim may be in the part that was cut, so "no matches" would be a guess.
    const window = citation({
      snippet: '…Общественные объединения равны перед законом. Никто не может быть принуждён…',
    })
    dock({
      open: [window],
      sources: new Map([
        [
          citationKey(window),
          { number: 2, question: 'о чём конституция', claim: 'Государство платит налоги' },
        ],
      ]),
    })
    expect(screen.getByText(/Фрагмент обрезан — сверьте по смыслу/)).toBeInTheDocument()
    expect(screen.queryByText(/Совпадений по словам нет/)).not.toBeInTheDocument()
  })

  it('does not paint the whole passage when the claim is the passage', () => {
    // An answer that copied the page marks nothing: a sweep over half the fragment says
    // "everything here", which is the same as saying nothing.
    dock({ sources: meta(1, 'объединения', citation().snippet) })
    expect(document.querySelectorAll('blockquote mark')).toHaveLength(0)
    expect(screen.queryByText(/Совпадений по словам нет/)).not.toBeInTheDocument()
  })

  it('shows the sentence that cited the source above the passage', () => {
    dock({ sources: meta(2, 'что сказано про объединения', 'Объединения равны перед законом') })
    const claim = screen.getByText('Объединения равны перед законом')
    expect(claim.closest('blockquote')).toHaveClass('border-rule')
  })

  it('says the quote is a stored fragment instead of letting it stop mid-sentence', () => {
    dock({
      open: [citation({ snippet: 'Общественные объединения равны перед законом. Никто не' })],
      activeKey: citationKey(citation()),
      sources: meta(1, 'объединения'),
    })
    // Sighted readers get the ellipsis and the link; the sentence itself is for the ear.
    expect(screen.getByText(/Цитата сохранена обрывком/)).toHaveClass('sr-only')
  })

  it('does not call a finished sentence a fragment', () => {
    dock()
    expect(screen.queryByText(/Цитата сохранена обрывком/)).not.toBeInTheDocument()
  })

  it('copies the passage with the source it has to be checked against', async () => {
    dock()
    await userEvent.click(screen.getByRole('button', { name: 'Скопировать фрагмент с источником' }))
    expect(copyText).toHaveBeenCalledWith(
      expect.stringContaining('Общественные объединения равны перед законом'),
    )
    expect(copyText).toHaveBeenCalledWith(
      expect.stringContaining('КОНСТИТУЦИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ, стр. 5–7'),
    )
    expect(
      await screen.findByRole('button', { name: 'Фрагмент с источником скопирован' }),
    ).toBeInTheDocument()
  })

  it('opens the page on Enter and copies it on C, but only while the panel has focus', async () => {
    dock()
    const panel = screen.getByRole('complementary', { name: 'Проверка источников' })
    expect(panel).toHaveFocus()

    // The reader went back to the answer: the panel no longer holds the keys.
    panel.blur()
    await userEvent.keyboard('{Enter}c')
    expect(navigate).not.toHaveBeenCalled()
    expect(copyText).not.toHaveBeenCalled()

    panel.focus()
    await userEvent.keyboard('c')
    expect(copyText).toHaveBeenCalledTimes(1)

    await userEvent.keyboard('{Enter}')
    expect(navigate).toHaveBeenCalledWith({
      to: '/corpus/$documentId',
      params: { documentId: 'doc-1' },
      search: { page_from: 4, page_to: 6 },
    })
  })

  it('walks the open sources with J and K and with the arrows', async () => {
    const second = citation({ chunk_id: 'chunk-2', page_from: 7, page_to: 7 })
    const { onActivate } = dock({
      open: [citation(), second],
      sources: new Map([
        [citationKey(citation()), { number: 1, question: '' }],
        [citationKey(second), { number: 2, question: '' }],
      ]),
    })

    await userEvent.keyboard('j')
    expect(onActivate).toHaveBeenLastCalledWith(citationKey(second))

    // The walk is a ring: "previous" from the first source is the last one, not a dead end.
    await userEvent.click(screen.getByRole('button', { name: 'Предыдущий источник' }))
    expect(onActivate).toHaveBeenLastCalledWith(citationKey(second))
  })

  it('leaves J and K to the page once the panel loses focus', async () => {
    const second = citation({ chunk_id: 'chunk-2', page_from: 7, page_to: 7 })
    const { onActivate } = dock({
      open: [citation(), second],
      sources: new Map([
        [citationKey(citation()), { number: 1, question: '' }],
        [citationKey(second), { number: 2, question: '' }],
      ]),
    })

    screen.getByRole('complementary', { name: 'Проверка источников' }).blur()
    await userEvent.keyboard('j')

    // A single letter that works everywhere is a shortcut the reader cannot escape.
    expect(onActivate).not.toHaveBeenCalled()
  })

  it('closes one source without a second close-all action', async () => {
    const second = citation({ chunk_id: 'chunk-2', page_from: 7, page_to: 7 })
    const { onClose } = dock({
      open: [citation(), second],
      sources: new Map([
        [citationKey(citation()), { number: 1, question: '' }],
        [citationKey(second), { number: 2, question: '' }],
      ]),
    })

    await userEvent.click(screen.getByRole('button', { name: 'Закрыть источник' }))
    expect(onClose).toHaveBeenCalledWith(citationKey(citation()))

    expect(screen.queryByRole('button', { name: 'Закрыть все' })).not.toBeInTheDocument()
  })

  it('closes on Escape, as every transient surface on the screen does', async () => {
    const { onCloseAll } = dock()
    await userEvent.keyboard('{Escape}')
    expect(onCloseAll).toHaveBeenCalledTimes(1)
  })

  it('says the document is gone instead of offering a link to it', () => {
    dock({
      documents: new Map([['doc-1', { title: null, missing: true }]]),
    })
    expect(screen.getByText(/Документа больше нет/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Открыть страницу/ })).not.toBeInTheDocument()
  })

  it('waits for the name of a live fragment instead of calling it gone', () => {
    // The agent's own search surfaces fragments before the answer names anything. A panel
    // that read the missing name as «the document is gone» told the reader a verdict about
    // a document nothing had looked up yet, and took away the way to its page.
    dock({
      documents: new Map([['doc-1', { title: null, missing: false, unnamed: true }]]),
    })
    expect(screen.getByText(/Источник ещё не назван/)).toBeInTheDocument()
    expect(screen.queryByText(/Документа больше нет/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Открыть страницу/ })).toBeInTheDocument()
  })

  it('offers the document when the source is there', () => {
    dock()
    expect(screen.getByRole('link', { name: /Открыть страницу/ })).toBeInTheDocument()
  })
})

describe('VerificationDock with a fragment cut from plain text', () => {
  it('prints the rows of a table as rows, not as one glued paragraph', () => {
    // D3 of the fragment audit: the dock had only `snippet`, went through the compatibility
    // path, and the legacy path glues a line that ends mid-sentence to the next one - so
    // the row mark `|` of the second record landed at the end of the first.
    const table = citation({
      snippet:
        '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400\n| Февраль 2026\u00a0·\u00a096 400',
      snippet_plain:
        '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400\n| Февраль 2026\u00a0·\u00a096 400',
    })
    dock({ open: [table], activeKey: citationKey(table) })

    const passage = screen.getByRole('blockquote', { hidden: true })
    const lines = (passage.textContent ?? '').split('\n').map((line) => line.trim())

    expect(lines).toHaveLength(3)
    expect(lines[0]).toContain('Период')
    expect(lines[1]).toContain('Январь 2026')
    expect(lines[2]).toContain('Февраль 2026')
  })

  it('still renders a citation recorded before the field existed', () => {
    // An old dialogue carries markup in `snippet` and nothing in `snippet_plain`: the dock
    // keeps the compatibility path, and the reader still gets the words, not the `<td>`.
    const old = citation({ snippet: '<table><tr><td>Долг</td><td>307</td></tr></table>' })
    dock({ open: [old], activeKey: citationKey(old) })

    expect(screen.getByRole('blockquote', { hidden: true }).textContent).toContain('307')
    expect(screen.getByRole('blockquote', { hidden: true }).textContent).not.toContain('<td')
  })

  it('draws the window as a grid when the citation carries table rows', () => {
    // ADR-0118: the dock is the other surface the grid belongs to. Same evidence, and the
    // reader can now see which number stands under which heading.
    const table = citation({
      snippet: '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400',
      snippet_plain: '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400',
      table_row: {
        header: ['Период', 'Сумма'],
        rows: [['Январь 2026', '96 400']],
        index: 0,
        total: 12,
      },
    } as Partial<Citation>)
    dock({ open: [table], activeKey: citationKey(table) })

    const grid = screen.getByRole('table')
    expect(within(grid).getByText('Период')).toBeInTheDocument()
    expect(within(grid).getByText('96 400')).toBeInTheDocument()
    // The rows leave the quote: the same numbers twice, the second time without headings.
    const quotes = screen.queryAllByRole('blockquote', { hidden: true })
    for (const quote of quotes) expect(quote.textContent ?? '').not.toContain('| ')
  })

  it('keeps the prose around the table and drops only its rows', () => {
    const mixed = citation({
      snippet:
        'Платёж вносится ежемесячно\n| Период\u00a0·\u00a0Сумма\n| Январь\u00a0·\u00a096 400',
      snippet_plain:
        'Платёж вносится ежемесячно\n| Период\u00a0·\u00a0Сумма\n| Январь\u00a0·\u00a096 400',
      table_row: { header: ['Период', 'Сумма'], rows: [['Январь', '96 400']], index: 0, total: 12 },
    } as Partial<Citation>)
    dock({ open: [mixed], activeKey: citationKey(mixed) })

    expect(screen.getByRole('table')).toBeInTheDocument()
    const text = screen
      .queryAllByRole('blockquote', { hidden: true })
      .map((quote) => quote.textContent ?? '')
      .join(' ')
    expect(text).toContain('Платёж вносится ежемесячно')
    expect(text).not.toContain('| ')
  })

  it('says which rows of the table the window shows', () => {
    // И5: сервер сообщает `index` и `total`, но до этой карточки они до экрана не доходили.
    const tail = citation({
      snippet: '| Период\u00a0·\u00a0Сумма\n| Июнь\u00a0·\u00a0103 200',
      snippet_plain: '| Период\u00a0·\u00a0Сумма\n| Июнь\u00a0·\u00a0103 200',
      table_row: {
        header: ['Период', 'Сумма'],
        rows: [['Июнь', '103 200']],
        index: 5,
        total: 12,
      },
    } as Partial<Citation>)
    dock({ open: [tail], activeKey: citationKey(tail) })

    expect(screen.getByText('строка 6 из 12')).toBeInTheDocument()
  })

  it('copies the window as text, headings and rows, whatever the panel draws', () => {
    // ADR-0118 changes the format, not the gesture: the reader takes away the window as TSV
    // with its headings, and the grid on screen does not alter that.
    const table = citation({
      snippet: '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400',
      snippet_plain: '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400',
      table_row: {
        header: ['Период', 'Сумма'],
        rows: [['Январь 2026', '96 400']],
        index: 0,
        total: 2,
      },
    } as Partial<Citation>)
    dock({ open: [table], activeKey: citationKey(table) })

    const copy = screen.getByRole('button', { name: /Скопировать фрагмент/ })
    expect(copy).toBeInTheDocument()
  })

  it('copies a table fragment as columns, headings first', async () => {
    // ADR-0118: what the reader takes away from a fragment of a table is TSV with the
    // headings. `«| Период · Сумма» — Договор` lands in a spreadsheet as one cell of text.
    const table = citation({
      snippet: '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400',
      snippet_plain: '| Период\u00a0·\u00a0Сумма\n| Январь 2026\u00a0·\u00a096 400',
      table_row: {
        header: ['Период', 'Сумма'],
        rows: [['Январь 2026', '96 400']],
        index: 0,
        total: 12,
      },
    } as Partial<Citation>)
    dock({ open: [table], activeKey: citationKey(table) })

    await userEvent.click(screen.getByRole('button', { name: /Скопировать фрагмент/ }))

    expect(copyText).toHaveBeenCalledWith('Период\tСумма\nЯнварь 2026\t96 400')
  })

  it('keeps the quote and its source for a fragment that is not a table', async () => {
    // Every other citation still travels as a quotation with the document named: a reader
    // pasting it into a note needs to know whose words those are.
    const prose = citation()
    dock({ open: [prose], activeKey: citationKey(prose) })

    await userEvent.click(screen.getByRole('button', { name: /Скопировать фрагмент/ }))

    expect(copyText).toHaveBeenCalledWith(
      expect.stringMatching(/^«.*» — КОНСТИТУЦИЯ.*, стр\. 5–7$/),
    )
  })
})
