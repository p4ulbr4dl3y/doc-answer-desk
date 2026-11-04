// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { JobStatus, SourceInfo } from '@/api/types'
import { ApiError } from '@/lib/errors'
import { QueueScreen } from '@/routes/QueueScreen'

const hooks = vi.hoisted(() => ({
  navigate: vi.fn(),
  useMe: vi.fn(),
  useJobs: vi.fn(),
  useJob: vi.fn(),
  useSources: vi.fn(),
  useScanSources: vi.fn(),
  useIngest: vi.fn(),
  useUpload: vi.fn(),
  useCancelJob: vi.fn(),
  useRetryJob: vi.fn(),
  useDeleteDocument: vi.fn(),
  useSearch: vi.fn(),
  invalidateQueries: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: () => true,
  queryKeys: { sources: ['sources'], jobs: ['jobs'] },
  useMe: hooks.useMe,
  useJobs: hooks.useJobs,
  useJob: hooks.useJob,
  useSources: hooks.useSources,
  useScanSources: hooks.useScanSources,
  useIngest: hooks.useIngest,
  useUpload: hooks.useUpload,
  useCancelJob: hooks.useCancelJob,
  useRetryJob: hooks.useRetryJob,
  useDeleteDocument: hooks.useDeleteDocument,
}))

vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ invalidateQueries: hooks.invalidateQueries }),
}))

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => hooks.navigate,
  useSearch: hooks.useSearch,
  Link: ({ children }: { children: React.ReactNode }) => <a href="#">{children}</a>,
}))

vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: () => {} }))

function job(overrides: Partial<JobStatus> = {}): JobStatus {
  return {
    job_id: 'job-1',
    state: 'failed',
    kind: 'upload',
    targets: ['scan-24.pdf'],
    current: '',
    stage: '',
    total: 1,
    processed: 1,
    error: 'TransientError: OCR server unreachable',
    retry_of: '',
    failures: [],
    created_at: '2026-11-03T17:13:11Z',
    started_at: '2026-11-03T17:13:11Z',
    finished_at: '2026-11-03T17:13:12Z',
    documents: [],
    ...overrides,
  } as JobStatus
}

function source(uri: string, documentId = ''): SourceInfo {
  return { uri, title: '', document_id: documentId } as SourceInfo
}

function given({ jobs = [], sources = [] }: { jobs?: JobStatus[]; sources?: SourceInfo[] }): void {
  hooks.useMe.mockReturnValue({ data: { kind: 'token', scopes: ['search', 'ingest'] } })
  hooks.useJobs.mockReturnValue({
    data: { jobs },
    isPending: false,
    isSuccess: true,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  hooks.useJob.mockReturnValue({ data: undefined, isPending: false, isError: false })
  hooks.useSources.mockReturnValue({
    data: { namespace: 'n', sources },
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  hooks.useScanSources.mockReturnValue({ mutateAsync: vi.fn(), reset: vi.fn(), isPending: false })
  hooks.useIngest.mockReturnValue({ mutateAsync: vi.fn(), isPending: false, isError: false })
  hooks.useUpload.mockReturnValue({ mutateAsync: vi.fn(), isError: false })
  hooks.useCancelJob.mockReturnValue({ mutateAsync: vi.fn(), isPending: false, reset: vi.fn() })
  hooks.useRetryJob.mockReturnValue({ mutateAsync: vi.fn(), isPending: false, reset: vi.fn() })
  hooks.useDeleteDocument.mockReturnValue({ mutateAsync: vi.fn(), isPending: false })
  hooks.useSearch.mockReturnValue({})
}

describe('QueueScreen', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('is one invitation while nothing has ever happened', () => {
    given({})
    render(<QueueScreen />)
    expect(screen.getByText('Перетащите файлы в любое место страницы')).toBeTruthy()
    expect(screen.getByLabelText('Добавить файлы')).toBeTruthy()
    // An empty log is not a section: it would take a card to say nothing happened.
    expect(screen.queryByText('Очередь')).toBeNull()
  })

  it('leads with the log once there is one', () => {
    given({ jobs: [job()] })
    render(<QueueScreen />)
    expect(screen.getByText('Очередь')).toBeTruthy()
    expect(screen.getByText('scan-24.pdf')).toBeTruthy()
    expect(screen.queryByText('Перетащите файлы в любое место страницы')).toBeNull()
  })

  it('opens the entry the address names', () => {
    given({ jobs: [job()] })
    hooks.useSearch.mockReturnValue({ job: 'job-1' })
    render(<QueueScreen />)
    expect(screen.getByRole('button', { expanded: true })).toBeTruthy()
    expect(screen.getByText('Сервис распознавания не ответил. Повторите позже.')).toBeTruthy()
  })

  it('offers the queue, not a retry, when the server has forgotten the job', async () => {
    const user = userEvent.setup()
    given({})
    hooks.useSearch.mockReturnValue({ job: 'old-job' })
    hooks.useJob.mockReturnValue({
      data: undefined,
      isPending: false,
      isError: true,
      error: new ApiError('NotFound', { code: 'NotFound', status: 404 }),
    })
    render(<QueueScreen />)

    expect(screen.getByText('Задание не найдено')).toBeTruthy()
    // Retrying the same address can only fail again; the way out is the queue without it.
    expect(screen.queryByRole('button', { name: 'Повторить' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'К очереди' }))
    expect(hooks.navigate).toHaveBeenCalledWith({ to: '/queue', search: {} })
  })

  it('sums the folder up in one line instead of a wall of checkboxes', () => {
    given({ sources: [source('a.pdf'), source('b.pdf')] })
    render(<QueueScreen />)
    expect(screen.getByText('В папке 2 файла к добавлению')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Добавить все' })).toBeTruthy()
    // No scan can change the answer before anything is indexed: the move is not offered.
    expect(screen.queryByRole('button', { name: 'Найти изменения' })).toBeNull()
  })

  it('offers the comparison only once there is something to compare against', () => {
    given({ sources: [source('a.pdf', 'doc-a'), source('b.pdf')] })
    render(<QueueScreen />)
    expect(screen.getByRole('button', { name: 'Найти изменения' })).toBeTruthy()
    expect(screen.getByText('В папке 1 файл к добавлению')).toBeTruthy()
  })
})
