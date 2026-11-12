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
  skipFile: vi.fn(),
  retried: vi.fn(),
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

vi.mock('./queue/useJobFiles', () => ({
  useJobFiles: (onRetried: (jobId: string) => void) => {
    hooks.retried.mockImplementation(onRetried)
    return {
      skip: hooks.skipFile,
      retry: () => hooks.retried('job-child'),
      rename: vi.fn(),
      busy: null,
      renaming: false,
      error: null,
    }
  },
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
  hooks.useIngest.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({ job_id: 'job-folder' }),
    reset: vi.fn(),
    isPending: false,
    isError: false,
  })
  hooks.useUpload.mockReturnValue({
    mutateAsync: vi.fn().mockResolvedValue({ job_id: 'job-upload' }),
    reset: vi.fn(),
    isError: false,
  })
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

  it('starts the comparison itself once there is something to compare against', () => {
    given({ sources: [source('a.pdf', 'doc-a'), source('b.pdf')] })
    render(<QueueScreen />)
    expect(screen.queryByRole('button', { name: 'Найти изменения' })).toBeNull()
    expect(hooks.useScanSources().mutateAsync).toHaveBeenCalled()
    expect(screen.getByText('В папке 1 файл к добавлению')).toBeTruthy()
  })

  it('adds the whole folder on one click, with no names and no list in between', async () => {
    const user = userEvent.setup()
    given({ sources: [source('a.pdf'), source('b.pdf')] })
    render(<QueueScreen />)

    await user.click(screen.getByRole('button', { name: 'Добавить все' }))

    expect(hooks.useIngest().mutateAsync).toHaveBeenCalledWith({ sources: ['a.pdf', 'b.pdf'] })
    expect(hooks.navigate).toHaveBeenCalledWith({ to: '/queue', search: { job: 'job-folder' } })
  })

  it('starts nothing when folder files are chosen: they wait to be named', async () => {
    const user = userEvent.setup()
    given({ sources: [source('a.pdf'), source('b.pdf'), source('c.pdf')] })
    render(<QueueScreen />)

    await user.click(screen.getByRole('button', { name: 'Выбрать…' }))
    await user.click(screen.getByRole('checkbox', { name: 'c.pdf, новый' }))
    await user.click(screen.getByRole('button', { name: 'К загрузке (2)' }))

    expect(hooks.useIngest().mutateAsync).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Название для a.pdf')).toBeTruthy()
    expect(screen.getByLabelText('Название для b.pdf')).toBeTruthy()
    // The line goes on offering only what was not taken: one file, counted once.
    expect(screen.getByText('В папке 1 файл к добавлению')).toBeTruthy()

    await user.type(screen.getByLabelText('Название для a.pdf'), 'Акт сверки')
    await user.click(screen.getByRole('button', { name: 'Убрать b.pdf' }))
    expect(screen.getByText('В папке 2 файла к добавлению')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Загрузить 1 файл' }))

    expect(hooks.useIngest().mutateAsync).toHaveBeenCalledWith({
      sources: ['a.pdf'],
      titles: { 'a.pdf': 'Акт сверки' },
    })
    expect(hooks.useUpload().mutateAsync).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('Название для a.pdf')).toBeNull()
  })

  it('sends files from the computer and from the folder on one button', async () => {
    const user = userEvent.setup()
    given({ sources: [source('contracts/act.pdf')] })
    render(<QueueScreen />)

    const scan = new File([new Uint8Array(4)], 'scan.pdf', { type: 'application/pdf' })
    await user.upload(screen.getByLabelText('Добавить файлы'), scan)
    // One file has nothing to choose from: it goes straight to the rows.
    await user.click(screen.getByRole('button', { name: 'Назвать…' }))
    await user.type(screen.getByLabelText('Название для act.pdf'), 'Акт')
    await user.click(screen.getByRole('button', { name: 'Загрузить 2 файла' }))

    expect(hooks.useUpload().mutateAsync).toHaveBeenCalledWith([{ file: scan, title: '' }])
    expect(hooks.useIngest().mutateAsync).toHaveBeenCalledWith({
      sources: ['contracts/act.pdf'],
      titles: { 'contracts/act.pdf': 'Акт' },
    })
  })

  it('keeps the folder rows when their request is refused, and sends the rest', async () => {
    const user = userEvent.setup()
    given({ sources: [source('act.pdf')] })
    hooks.useIngest.mockReturnValue({
      mutateAsync: vi.fn().mockRejectedValue(new Error('refused')),
      reset: vi.fn(),
      isPending: false,
      isError: false,
    })
    render(<QueueScreen />)

    const scan = new File([new Uint8Array(4)], 'scan.pdf', { type: 'application/pdf' })
    await user.upload(screen.getByLabelText('Добавить файлы'), scan)
    await user.click(screen.getByRole('button', { name: 'Назвать…' }))
    await user.click(screen.getByRole('button', { name: 'Загрузить 2 файла' }))

    expect(screen.queryByLabelText('Название для scan.pdf')).toBeNull()
    expect(screen.getByLabelText('Название для act.pdf')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Загрузить 1 файл' })).toBeTruthy()
  })

  it('tells two chosen files with one name apart by their folders', async () => {
    const user = userEvent.setup()
    given({ sources: [source('contracts/note.txt'), source('scans/note.txt')] })
    render(<QueueScreen />)

    await user.click(screen.getByRole('button', { name: 'Выбрать…' }))
    await user.click(screen.getByRole('button', { name: 'К загрузке (2)' }))

    expect(screen.getByLabelText('Название для note.txt, scans/note.txt')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Убрать note.txt, contracts/note.txt' })).toBeTruthy()
  })

  it('hands the open card its files: one is taken back, one is read again in a new job', async () => {
    const units = [
      { index: 0, label: 'a.pdf', title: '', state: 'failed', document_id: '', attempts: 1 },
      { index: 1, label: 'b.pdf', title: '', state: 'pending', document_id: '', attempts: 0 },
    ]
    given({
      jobs: [
        job({ job_id: 'job-live', state: 'running', error: null, units } as Partial<JobStatus>),
        job({ job_id: 'job-old', state: 'partial', units } as Partial<JobStatus>),
      ],
    })
    hooks.useSearch.mockReturnValue({ job: 'job-live' })
    const { rerender } = render(<QueueScreen />)

    await userEvent.click(screen.getByRole('button', { name: 'Убрать b.pdf из задания' }))
    expect(hooks.skipFile).toHaveBeenCalledWith('job-live', 1)

    hooks.useSearch.mockReturnValue({ job: 'job-old' })
    rerender(<QueueScreen />)
    await userEvent.click(screen.getByRole('button', { name: 'Прочитать' }))
    expect(hooks.navigate).toHaveBeenCalledWith({ to: '/queue', search: { job: 'job-child' } })
  })
})
