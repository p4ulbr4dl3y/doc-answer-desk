// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Citation } from '@/api/types'
import { citationKey } from '@/lib/citation'

import type { DocumentRef } from './Answer'
import { VerificationDock } from './VerificationDock'
import type { SourceMeta } from './VerificationDock'

vi.mock('@tanstack/react-router', () => ({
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

function meta(number = 2, question = 'что сказано про объединения'): Map<string, SourceMeta> {
  return new Map([[citationKey(citation()), { number, question }]])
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
})

describe('VerificationDock', () => {
  it('prints the number the answer gave the source, not the tab count', () => {
    dock({ sources: meta(2) })
    expect(screen.getByText('2')).toBeInTheDocument()
    expect(screen.getByText(/стр\. 5–7/)).toBeInTheDocument()
  })

  it('takes the focus when it opens, so a keyboard reader is already reading it', () => {
    dock()
    expect(screen.getByRole('complementary', { name: 'Проверка источников' })).toHaveFocus()
  })

  it('marks the words of the question inside the passage', () => {
    dock({ sources: meta(1, 'про общественные объединения') })
    const marks = screen.getAllByText(/объединени/i).filter((node) => node.tagName === 'MARK')
    expect(marks.length).toBeGreaterThan(0)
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

  it('copies the passage, and says what it copied', async () => {
    dock()
    await userEvent.click(screen.getByRole('button', { name: 'Скопировать фрагмент' }))
    expect(copyText).toHaveBeenCalledWith(expect.stringContaining('Общественные объединения'))
    expect(await screen.findByRole('button', { name: 'Фрагмент скопирован' })).toBeInTheDocument()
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

  it('closes one source and all of them', async () => {
    const second = citation({ chunk_id: 'chunk-2', page_from: 7, page_to: 7 })
    const { onClose, onCloseAll } = dock({
      open: [citation(), second],
      sources: new Map([
        [citationKey(citation()), { number: 1, question: '' }],
        [citationKey(second), { number: 2, question: '' }],
      ]),
    })

    await userEvent.click(screen.getByRole('button', { name: 'Закрыть источник' }))
    expect(onClose).toHaveBeenCalledWith(citationKey(citation()))

    await userEvent.click(screen.getByRole('button', { name: 'Закрыть все' }))
    expect(onCloseAll).toHaveBeenCalled()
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
    expect(screen.queryByRole('link', { name: /Открыть документ/ })).not.toBeInTheDocument()
  })

  it('offers the document when the source is there', () => {
    dock()
    expect(screen.getByRole('link', { name: /Открыть документ/ })).toBeInTheDocument()
  })
})
