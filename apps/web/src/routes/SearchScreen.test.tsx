// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SearchScreen } from './SearchScreen'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, ...rest }: { children: React.ReactNode }) => <a {...rest}>{children}</a>,
  useSearch: () => ({ q: params.q, k: 10 }),
  useNavigate: () => () => undefined,
}))

const params = vi.hoisted(() => ({ q: '' as string | undefined }))

const search = vi.hoisted(() => ({
  data: undefined as unknown,
  isPending: true,
  isError: false,
  error: null as unknown,
  refetch: () => undefined,
}))

vi.mock('@/api/queries', () => ({
  can: () => true,
  useMe: () => ({ data: { scopes: ['search'] }, isPending: false, isError: false }),
  useChunkSearch: () => search,
  useDocumentNames: () => new Map(),
}))

vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: () => undefined }))

beforeEach(() => {
  params.q = undefined
  search.data = undefined
  search.isPending = true
  search.isError = false
})

describe('SearchScreen', () => {
  it('says nothing to a screen reader until something is asked', () => {
    render(<SearchScreen />)

    // An idle query is still `isPending` — React Query's word for "no data yet" — so the
    // status line announced a search on an empty screen, before anyone had typed.
    expect(screen.getByRole('status')).toHaveTextContent('')
  })

  it('says that it is searching while it is', () => {
    params.q = 'сроки оплаты'
    render(<SearchScreen />)

    expect(screen.getByRole('status')).toHaveTextContent('Ищу в документах')
  })

  it('does not ask the server for a question the reader has not sent', async () => {
    render(<SearchScreen />)

    const field = screen.getByRole('searchbox', { name: 'Что найти' })
    await userEvent.type(field, 'оплаты')
    // Typing fills the field; the screen searches when the reader says so.
    expect(screen.getByRole('status')).toHaveTextContent('')
  })
})
