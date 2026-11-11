// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { SessionNotices } from './SessionNotices'

const defaults = {
  showSession: true,
  pending: false,
  hasSessionError: false,
  sessionError: null,
  onRetrySession: vi.fn(),
  hasCorpusError: false,
  corpusError: null,
  onRetryCorpus: vi.fn(),
}

describe('SessionNotices', () => {
  it('hides the session state when a live or incoming question is shown, but not corpus errors', () => {
    render(
      <SessionNotices
        {...defaults}
        showSession={false}
        pending
        hasSessionError
        sessionError={new Error('session')}
        hasCorpusError
        corpusError={new Error('corpus')}
      />,
    )
    expect(screen.queryByText('Загружаю диалог…')).toBeNull()
    expect(screen.queryByText('Диалог не загрузился')).toBeNull()
    expect(screen.getByText('Документы не загрузились')).toBeTruthy()
  })

  it('shows session loading and independent retry actions', () => {
    const retrySession = vi.fn()
    const retryCorpus = vi.fn()
    const { rerender } = render(<SessionNotices {...defaults} pending />)
    expect(screen.getByText('Загружаю диалог…')).toBeTruthy()
    rerender(
      <SessionNotices
        {...defaults}
        hasSessionError
        sessionError={new Error('session')}
        onRetrySession={retrySession}
        hasCorpusError
        corpusError={new Error('corpus')}
        onRetryCorpus={retryCorpus}
      />,
    )
    const retries = screen.getAllByRole('button', { name: /повтор/i })
    expect(retries).toHaveLength(2)
    if (!retries[0] || !retries[1]) throw new Error('retry buttons missing')
    fireEvent.click(retries[0])
    fireEvent.click(retries[1])
    expect(retrySession).toHaveBeenCalledOnce()
    expect(retryCorpus).toHaveBeenCalledOnce()
  })
})
