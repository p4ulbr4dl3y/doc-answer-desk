// @vitest-environment jsdom
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import type { JobStatus } from '@/api/types'
import type { JobUnit } from '@/lib/jobUnits'

import { type JobFileActions, JobFiles } from './JobFiles'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, params }: { children: ReactNode; params: { documentId: string } }) => (
    <a href={`/corpus/${params.documentId}`}>{children}</a>
  ),
}))

function unit(index: number, state: JobUnit['state'], rest: Partial<JobUnit> = {}): JobUnit {
  return {
    index,
    label: `folder/file-${index}.pdf`,
    title: '',
    state,
    document_id: '',
    attempts: 0,
    ...rest,
  }
}

function job(units: JobUnit[], rest: Partial<JobStatus> = {}): JobStatus {
  return {
    job_id: 'job-1',
    state: 'running',
    kind: 'sources',
    targets: units.map((each) => each.label),
    current: '',
    stage: 'ocr',
    total: units.length,
    processed: 0,
    retry_of: '',
    failures: [],
    created_at: '2026-11-03T17:13:11Z',
    documents: [],
    units,
    ...rest,
  } as JobStatus
}

function actions(rest: Partial<JobFileActions> = {}): JobFileActions {
  return {
    skip: vi.fn(),
    retry: vi.fn(),
    rename: vi.fn().mockResolvedValue(true),
    busy: null,
    renaming: false,
    error: null,
    ...rest,
  }
}

function rows() {
  return screen.getAllByRole('listitem')
}

describe('JobFiles', () => {
  it('says where every file stands', () => {
    render(
      <JobFiles
        job={job(
          [
            unit(0, 'done', { document_id: 'doc-0', title: 'Договор' }),
            unit(1, 'running'),
            unit(2, 'pending'),
            unit(3, 'skipped'),
          ],
          {
            documents: [{ document_id: 'doc-0', pages: 3 } as JobStatus['documents'][number]],
          },
        )}
        actions={actions()}
      />,
    )

    const [done, reading, waiting, gone] = rows()
    expect(within(done!).getByRole('link', { name: 'Договор' })).toHaveAttribute(
      'href',
      '/corpus/doc-0',
    )
    expect(done).toHaveTextContent('file-0.pdf')
    expect(done).toHaveTextContent('готов')
    expect(reading).toHaveTextContent('читается · Распознавание текста')
    expect(waiting).toHaveTextContent('ждёт')
    expect(gone).toHaveTextContent('убран')
    expect(screen.getByText('Файлы (3, убрано 1)')).toBeInTheDocument()
    // A read file is a document: nothing is done to it here.
    expect(within(done!).queryByRole('button')).toBeNull()
    expect(within(gone!).queryByRole('button')).toBeNull()
  })

  it('takes a waiting file back and skips the one being read', async () => {
    const act = actions()
    render(<JobFiles job={job([unit(0, 'running'), unit(1, 'pending')])} actions={act} />)

    await userEvent.click(screen.getByRole('button', { name: 'Пропустить' }))
    await userEvent.click(screen.getByRole('button', { name: 'Убрать file-1.pdf из задания' }))

    expect(act.skip).toHaveBeenNthCalledWith(1, 'job-1', 0)
    expect(act.skip).toHaveBeenNthCalledWith(2, 'job-1', 1)
  })

  it('names a waiting file and closes the field once the name is saved', async () => {
    const act = actions()
    render(<JobFiles job={job([unit(0, 'pending')])} actions={act} />)

    await userEvent.click(screen.getByRole('button', { name: 'Назвать' }))
    await userEvent.type(screen.getByRole('textbox'), '  Акт сверки {Enter}')

    expect(act.rename).toHaveBeenCalledWith('job-1', 0, 'Акт сверки')
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('keeps the field open when the name was refused, and Escape leaves it', async () => {
    const act = actions({ rename: vi.fn().mockResolvedValue(false) })
    render(<JobFiles job={job([unit(0, 'pending', { title: 'Был' })])} actions={act} />)

    await userEvent.click(screen.getByRole('button', { name: 'Переименовать' }))
    expect(screen.getByRole('textbox')).toHaveValue('Был')
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('explains a failed file and reads it again alone', async () => {
    const act = actions()
    render(
      <JobFiles
        job={job(
          [
            unit(0, 'failed', { error: 'PermanentError: scan is corrupt' }),
            unit(1, 'failed', { error: 'TransientError: OCR server unreachable' }),
            unit(2, 'pending'),
          ],
          { state: 'partial', stage: '' },
        )}
        actions={act}
      />,
    )

    const [broken, flaky, unread] = rows()
    expect(broken).toHaveTextContent('повтор не поможет')
    expect(broken).toHaveTextContent('PermanentError: scan is corrupt')
    expect(flaky).toHaveTextContent('Сервис распознавания не ответил')
    expect(flaky).not.toHaveTextContent('TransientError')
    expect(unread).toHaveTextContent('не прочитан')

    await userEvent.click(within(flaky!).getByRole('button', { name: 'Повторить' }))
    await userEvent.click(within(unread!).getByRole('button', { name: 'Прочитать' }))
    expect(act.retry).toHaveBeenNthCalledWith(1, 'job-1', 1)
    expect(act.retry).toHaveBeenNthCalledWith(2, 'job-1', 2)
    // The job is finished: nothing is left to take back.
    expect(screen.queryByRole('button', { name: /Убрать/ })).toBeNull()
  })

  it('is read-only without actions and words a conflict for a person', () => {
    const { rerender } = render(<JobFiles job={job([unit(0, 'pending')])} />)
    expect(screen.queryByRole('button')).toBeNull()

    rerender(
      <JobFiles
        job={job([unit(0, 'pending')])}
        actions={actions({ error: { status: 409, message: 'x' } })}
      />,
    )
    expect(screen.getByText(/Файл уже в работе или обработан/)).toBeInTheDocument()
  })
})

describe('how a finished file was read', () => {
  const report = (read: Record<string, number>) =>
    ({ document_id: 'doc-0', pages: 14, chunks: 3, read }) as unknown as JobStatus['documents'][0]

  it('prints the count by path after the pages, so a quick-only scan is noticed here', () => {
    render(
      <JobFiles
        job={job([unit(0, 'done', { document_id: 'doc-0' })], {
          state: 'done',
          documents: [report({ digital: 2, fast: 11, vlm: 1 })],
        })}
      />,
    )

    expect(screen.getByText(/из файла 2 · быстро 11 · точно 1/)).toBeInTheDocument()
  })

  it('prints nothing on a pipeline that reads one way only', () => {
    render(
      <JobFiles
        job={job([unit(0, 'done', { document_id: 'doc-0' })], {
          state: 'done',
          documents: [report({ digital: 0, fast: 0, vlm: 0 })],
        })}
      />,
    )

    expect(screen.queryByText(/быстро|точно|из файла/)).toBeNull()
  })
})
