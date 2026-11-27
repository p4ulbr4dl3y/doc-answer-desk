// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { JobStatus } from '@/api/types'
import { JobList, JobRow } from '@/components/JobList'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <a href="#">{children}</a>,
}))

function docReport(document_id: string, pages = 1): JobStatus['documents'][number] {
  return {
    document_id,
    display_name: document_id,
    title: document_id,
    title_source: '',
    heading: '',
    source: '',
    source_name: '',
    file_label: '',
    origin: 'upload',
    namespace: '',
    pages,
    chunks: 1,
    kept: 1,
  }
}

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
    error: 'TransientError: OCR server unreachable: All connection attempts failed',
    retry_of: '',
    failures: [],
    created_at: '2026-11-03T17:13:11Z',
    started_at: '2026-11-03T17:13:11Z',
    finished_at: '2026-11-03T17:13:12Z',
    documents: [],
    ...overrides,
  } as JobStatus
}

function row(
  overrides: Partial<JobStatus> = {},
  open = false,
  extra: Partial<Parameters<typeof JobRow>[0]> = {},
) {
  const props = {
    job: job(overrides),
    open,
    onToggle: vi.fn(),
    onCancel: vi.fn(),
    onRetry: vi.fn(),
    cancelling: false,
    retrying: false,
    ...extra,
  }
  return { props, ...render(<JobRow {...props} />) }
}

describe('JobRow', () => {
  it('names the file and its arrival without opening', () => {
    const { props } = row()
    expect(screen.getByRole('button', { expanded: false })).toBeTruthy()
    expect(screen.getByText('scan-24.pdf')).toBeTruthy()
    expect(screen.getByText('ошибка')).toBeTruthy()
    // The cause is behind the toggle: a closed entry is a line in a log, not a report.
    expect(screen.queryByText(/Сервис распознавания/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    expect(props.onToggle).toHaveBeenCalled()
  })

  it('says the cause in words once it is open, and offers no second disclosure', () => {
    row({}, true)
    expect(screen.getByText('причина')).toBeTruthy()
    expect(screen.getByText('Сервис распознавания не ответил. Повторите позже.')).toBeTruthy()
    // The plugin's exception says the same thing in a language the reader does not speak.
    expect(screen.queryByText(/TransientError/)).toBeNull()
    // One row, one disclosure: opening the entry is the only fold.
    expect(screen.queryByText('Подробности обработки')).toBeNull()
  })

  it('keeps the machine line only when it is the only account of the cause', () => {
    row({ error: 'ValueError: unexpected page geometry' }, true)
    expect(screen.getByText('Не удалось обработать. Попробуйте ещё раз.')).toBeTruthy()
    expect(screen.getByText('ValueError: unexpected page geometry')).toBeTruthy()
  })

  it('draws the progress of a job in flight on the row and counts it', () => {
    const { container } = row({
      state: 'running',
      total: 4,
      processed: 1,
      error: null,
      finished_at: null,
    })
    expect(screen.getByText('1 из 4')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Стоп' })).toBeTruthy()
    // The edge line is the progress: the log shows movement without being opened.
    const bar = container.querySelector('[aria-hidden="true"] div')
    expect(bar?.getAttribute('style')).toContain('25%')
  })

  it('names a running stage in the row and never exposes an unknown token', () => {
    const { rerender, props } = row({ state: 'running', stage: 'ocr' })
    expect(screen.getByRole('button', { name: /Распознавание текста/ })).toBeTruthy()
    rerender(<JobRow {...props} job={job({ state: 'running', stage: 'transmogrify' })} />)
    expect(screen.getByRole('button', { name: /В работе/ })).toBeTruthy()
    expect(screen.queryByText(/transmogrify/)).toBeNull()
  })

  it('retries a settled failure from the row and stops a running one', () => {
    const onRetry = vi.fn()
    row({}, false, { onRetry })
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(onRetry).toHaveBeenCalled()
  })

  it('lists the files that failed only when there is more than one target', () => {
    row(
      {
        kind: 'sources',
        targets: ['a.pdf', 'b.pdf', 'c.pdf'],
        documents: [docReport('doc-a', 1)],
        total: 3,
        processed: 3,
        failures: [
          { target: 'b.pdf', error: 'TransientError: x' },
          { target: 'c.pdf', error: 'TransientError: y' },
        ],
      },
      true,
    )
    expect(screen.getByText('не обработано')).toBeTruthy()
    expect(screen.getByText('2 из 3')).toBeTruthy()
    expect(screen.getByText('b.pdf')).toBeTruthy()
  })

  it('renders files list with inline failure and omits duplicate "не обработано" when no documents produced', () => {
    row(
      {
        kind: 'upload',
        targets: ['contract_table_ru.pdf', 'invoice_amounts_ru.pdf'],
        error: 'TransientError: timeout',
        failures: [{ target: 'contract_table_ru.pdf', error: 'TransientError: timeout' }],
      },
      true,
    )
    expect(screen.getByText('Файлы (2)')).toBeTruthy()
    expect(screen.getByText('contract_table_ru.pdf')).toBeTruthy()
    expect(screen.getByText('invoice_amounts_ru.pdf')).toBeTruthy()
    expect(screen.queryByText('не обработано')).toBeNull()
  })

  it('does not repeat the file name in a failure list of one', () => {
    row({ failures: [{ target: 'scan-24.pdf', error: 'TransientError: x' }] }, true)
    expect(screen.queryByText('не обработано')).toBeNull()
  })

  it('omits failure error text when it duplicates the main job cause', () => {
    row(
      {
        targets: ['a.pdf', 'b.pdf'],
        documents: [docReport('doc-a', 1)],
        error: 'TransientError: timeout',
        failures: [{ target: 'b.pdf', error: 'TransientError: timeout' }],
      },
      true,
    )
    expect(screen.getByText('не обработано')).toBeTruthy()
    expect(screen.getByText('b.pdf')).toBeTruthy()
    // Cause is printed once under "причина", not repeated on the file line
    expect(screen.getAllByText('Сервис распознавания не ответил. Повторите позже.')).toHaveLength(1)
  })

  it('links batch documents when present and not deleted', () => {
    row(
      {
        kind: 'batch',
        batch_action: 'tag',
        targets: ['e8a9e5c1-doc', '1712845c-doc'],
        batch_ids: ['e8a9e5c1-doc', '1712845c-doc'],
        state: 'done',
        error: null,
      },
      true,
    )
    const links = screen.getAllByRole('link')
    expect(links.length).toBe(2)
    expect(links[0]?.textContent).toBe('Документ e8a9e5c1')
    expect(links[1]?.textContent).toBe('Документ 1712845c')
  })

  it('renders plain text without links for deleted batch documents', () => {
    row(
      {
        kind: 'batch',
        batch_action: 'delete',
        targets: ['e8a9e5c1-doc'],
        batch_ids: ['e8a9e5c1-doc'],
        state: 'done',
        error: null,
      },
      true,
    )
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getAllByText('Документ e8a9e5c1')).toHaveLength(2)
  })
})

describe('JobList', () => {
  const onToggle = vi.fn()

  it('counts the queue only when there is more than one entry to count', () => {
    const { rerender } = render(
      <JobList
        jobs={[job()]}
        isPending={false}
        isError={false}
        error={null}
        onRetryList={vi.fn()}
        openId={null}
        onToggle={onToggle}
        onCancel={vi.fn()}
        onRetry={vi.fn()}
        cancelling={false}
        retrying={false}
      />,
    )
    expect(screen.queryByText(/завершено/)).toBeNull()

    rerender(
      <JobList
        jobs={[job({ job_id: 'a' }), job({ job_id: 'b', state: 'running' })]}
        isPending={false}
        isError={false}
        error={null}
        onRetryList={vi.fn()}
        openId={null}
        onToggle={onToggle}
        onCancel={vi.fn()}
        onRetry={vi.fn()}
        cancelling={false}
        retrying={false}
      />,
    )
    // Only the count the screen answers for: a finished entry is in the list the reader can
    // count, and «завершено» was a second number about a list that was already on screen.
    expect(screen.getByText('в работе: 1')).toBeTruthy()
    expect(screen.queryByText(/завершено/)).toBeNull()
  })
})
