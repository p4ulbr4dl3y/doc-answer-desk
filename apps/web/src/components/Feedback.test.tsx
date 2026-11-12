// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { submitFeedback } from '@/api/feedback'

import { Feedback } from './Feedback'

vi.mock('@/api/feedback', () => ({ submitFeedback: vi.fn() }))

beforeEach(() => {
  vi.resetAllMocks()
  Element.prototype.scrollIntoView = vi.fn()
})

describe('feedback', () => {
  it('explains disclosure and sends only after confirmation', async () => {
    vi.mocked(submitFeedback).mockResolvedValue({} as never)
    render(<Feedback sessionId="s1" sessionStartedAt="start" answerSeq={4} />)
    const helpful = screen.getByRole('button', { name: 'Полезно' })
    expect(helpful).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(helpful)
    expect(helpful).toHaveAttribute('aria-pressed', 'true')
    expect(helpful.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(submitFeedback).not.toHaveBeenCalled()
    expect(screen.getByText(/проверяющий получит этот вопрос/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Отправить отзыв' }))
    expect(submitFeedback).toHaveBeenCalledWith('s1', 4, {
      rating: 'helpful',
      reason: null,
      comment: '',
      consent: true,
      session_started_at: 'start',
    })
    expect(screen.getByRole('status')).toHaveTextContent('Отзыв отправлен')
  })

  it('requires a problem reason and keeps the form when sending fails', async () => {
    vi.mocked(submitFeedback).mockRejectedValue(new Error('offline'))
    render(<Feedback sessionId="s1" sessionStartedAt="start" answerSeq={4} />)
    const problem = screen.getByRole('button', { name: 'Есть проблема' })
    await userEvent.click(problem)
    expect(problem).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Полезно' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('button', { name: 'Отправить отзыв' })).toBeDisabled()
    await userEvent.click(screen.getByRole('combobox', { name: 'Что не так?' }))
    await userEvent.click(screen.getByRole('option', { name: 'Неверный или неполный ответ' }))
    await userEvent.type(screen.getByLabelText('Комментарий (необязательно)'), 'Ошибка')
    await userEvent.click(screen.getByRole('button', { name: 'Отправить отзыв' }))
    expect(submitFeedback).toHaveBeenCalledWith('s1', 4, {
      rating: 'problem',
      reason: 'answer',
      comment: 'Ошибка',
      consent: true,
      session_started_at: 'start',
    })
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(screen.getByLabelText('Комментарий (необязательно)')).toHaveValue('Ошибка')
  })
})
