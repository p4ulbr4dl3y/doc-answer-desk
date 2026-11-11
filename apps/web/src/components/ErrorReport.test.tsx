// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'

import { client, send } from '@/api/client'
import { feedbackAvailability } from '@/api/feedback'
import { ApiError } from '@/lib/errors'

import { ErrorReport } from './ErrorReport'

vi.mock('@/api/feedback', () => ({ feedbackAvailability: vi.fn() }))
vi.mock('@/api/client', () => ({ client: { POST: vi.fn() }, send: vi.fn() }))

beforeEach(() => vi.resetAllMocks())

it('explains the disclosure and sends only after explicit confirmation', async () => {
  vi.mocked(feedbackAvailability).mockResolvedValue({ available: true })
  vi.mocked(send).mockResolvedValue({})
  render(
    <ErrorReport
      error={
        new ApiError('secret diagnostic', {
          code: 'Failure',
          status: 503,
          requestId: '1234567890abcdef',
        })
      }
    />,
  )
  await userEvent.click(screen.getByRole('button', { name: 'Сообщить об ошибке' }))
  expect(client.POST).not.toHaveBeenCalled()
  expect(await screen.findByText(/автоматически не передаются/)).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Комментарий (необязательно)'), 'Не работает')
  await userEvent.click(screen.getByRole('button', { name: 'Отправить сообщение' }))
  expect(client.POST).toHaveBeenCalledWith('/v1/error-reports', {
    body: {
      category: 'server',
      status: 503,
      request_id: '1234567890abcdef',
      comment: 'Не работает',
      consent: true,
    },
  })
  expect(await screen.findByRole('status')).toHaveTextContent('Сообщение отправлено')
})

it('does not send on cancel or when storage is unavailable', async () => {
  vi.mocked(feedbackAvailability).mockResolvedValue({ available: false })
  render(<ErrorReport error={new Error('secret')} />)
  await userEvent.click(screen.getByRole('button', { name: 'Сообщить об ошибке' }))
  expect(await screen.findByText(/Отправка сейчас недоступна/)).toBeInTheDocument()
  expect(client.POST).not.toHaveBeenCalled()
})
