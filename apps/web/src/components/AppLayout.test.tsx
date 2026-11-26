// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { JobStatus } from '@/api/types'
import { AppLayout } from '@/components/AppLayout'

const route = vi.hoisted(() => ({ pathname: '/' }))

const hooks = vi.hoisted(() => ({
  useMe: vi.fn(),
  useJobs: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: (me: { scopes: string[] } | undefined, scope: string) =>
    Boolean(me?.scopes.some((value) => value === '*' || value === scope)),
  useMe: hooks.useMe,
  useJobs: hooks.useJobs,
}))

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
  Outlet: () => null,
  useMatchRoute: () => () => false,
  useRouterState: ({
    select,
  }: {
    select: (state: { location: { pathname: string } }) => unknown
  }) => select({ location: { pathname: route.pathname } }),
}))

// The layout's furniture is not what this file measures: the progress strip is.
vi.mock('@/components/CommandPalette', () => ({ CommandPalette: () => null }))
vi.mock('@/components/AccountMenu', () => ({
  AccountMenu: () => null,
  AccountTab: () => null,
}))
vi.mock('@/components/TokenScreen', () => ({ TokenScreen: () => null }))

function job(overrides: Partial<JobStatus> = {}): JobStatus {
  return {
    job_id: 'job-1',
    state: 'running',
    kind: 'upload',
    targets: ['scan.pdf'],
    current: '',
    stage: '',
    total: 5,
    processed: 2,
    error: null,
    retry_of: '',
    failures: [],
    created_at: '2026-11-03T17:13:11Z',
    started_at: '2026-11-03T17:13:11Z',
    finished_at: null,
    documents: [],
    ...overrides,
  } as JobStatus
}

function given(jobs: JobStatus[]): void {
  hooks.useMe.mockReturnValue({
    data: { kind: 'token', scopes: ['ask'] },
    isPending: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  hooks.useJobs.mockReturnValue({
    data: { jobs },
    isPending: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  route.pathname = '/'
})

describe('the processing strip', () => {
  it('says work is happening without inventing a fraction', () => {
    // `total: null` is "the server has not counted yet". Treating it as `processed` made a
    // running job read «5 из 5» at 100% — a number nobody sent.
    given([job({ total: null, processed: 5 })])
    const { container } = render(<AppLayout />)

    expect(screen.getByText('Идёт обработка')).toBeTruthy()
    expect(screen.queryByText('5 из 5')).toBeNull()
    // No bar over an unknown denominator: there is nothing to fill.
    expect(container.querySelector('span[style]')).toBeNull()
  })

  it('prints the fraction only when every running job has a confirmed total', () => {
    given([
      job({ job_id: 'a', total: 5, processed: 2 }),
      job({ job_id: 'b', total: 3, processed: 1 }),
    ])
    const { container } = render(<AppLayout />)

    expect(screen.getByText('3 из 8')).toBeTruthy()
    const bar = container.querySelector('span[style]')
    expect(bar?.getAttribute('style')).toContain('38%')
    expect(screen.getByText(', идёт обработка, 3 из 8')).toBeTruthy()
  })

  it('waits for a total before attaching a fraction to the tab', () => {
    given([job({ total: null, processed: 4 })])
    render(<AppLayout />)

    expect(screen.getByText(', идёт обработка')).toBeTruthy()
    expect(screen.queryByText(/из/)).toBeNull()
  })
})
