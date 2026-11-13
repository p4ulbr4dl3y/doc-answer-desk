import { useId, useState } from 'react'

import { submitFeedback } from '@/api/feedback'
import type { FeedbackRequest } from '@/api/types'
import { describeError } from '@/lib/errors'
import { BOUNDS } from '@/lib/wire'

import { Select } from './select'
import { Button, IconButton } from './ui'

type Rating = FeedbackRequest['rating']
type Reason = NonNullable<FeedbackRequest['reason']>

const REASONS: { value: Reason; label: string }[] = [
  { value: 'answer', label: 'Неверный или неполный ответ' },
  { value: 'source', label: 'Источник не подтверждает ответ' },
  { value: 'search', label: 'Не найден нужный документ' },
  { value: 'ocr', label: 'Ошибка распознавания' },
  { value: 'refusal', label: 'Система не ответила, хотя ответ есть' },
  { value: 'other', label: 'Другое' },
]

/** The submission is explicit: neither button sends dialogue data by itself. */
export function Feedback({
  sessionId,
  answerSeq,
  sessionStartedAt,
}: {
  sessionId: string
  answerSeq: number
  sessionStartedAt: string
}) {
  const id = useId()
  const [rating, setRating] = useState<Rating | null>(null)
  const [reason, setReason] = useState<Reason | ''>('')
  const [comment, setComment] = useState('')
  const [pending, setPending] = useState(false)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function submit() {
    if (!rating || (rating === 'problem' && !reason) || pending) return
    setPending(true)
    setError(null)
    try {
      await submitFeedback(sessionId, answerSeq, {
        rating,
        session_started_at: sessionStartedAt,
        reason: rating === 'problem' ? (reason as Reason) : null,
        comment,
        consent: true,
      })
      setRating(null)
      setSent(true)
    } catch (cause) {
      setError(cause)
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="mt-3 border-t border-rule pt-2" aria-label="Обратная связь об ответе">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-caption text-ink-soft">Ответ помог?</span>
        <IconButton
          icon="thumbUp"
          label="Полезно"
          variant={rating === 'helpful' ? 'secondary' : 'ghost'}
          pressed={rating === 'helpful'}
          onClick={() => {
            setRating('helpful')
            setSent(false)
          }}
        />
        <IconButton
          icon="thumbDown"
          label="Есть проблема"
          variant={rating === 'problem' ? 'secondary' : 'ghost'}
          pressed={rating === 'problem'}
          onClick={() => {
            setRating('problem')
            setSent(false)
          }}
        />
        {sent ? (
          <span role="status" className="text-caption text-ink-soft">
            Отзыв отправлен
          </span>
        ) : null}
      </div>
      {rating ? (
        <div className="mt-2 space-y-2">
          <p className="text-small text-ink-soft">
            При отправке проверяющий получит этот вопрос, ответ, источники, результат углублённого
            поиска и ваш комментарий. Остальной диалог ему не откроется. Отзыв удаляется вместе с
            диалогом.
          </p>
          {rating === 'problem' ? (
            <>
              <span className="block text-small text-ink">Что не так?</span>
              <Select
                label="Что не так?"
                value={reason}
                onChange={(value) => setReason(value as Reason | '')}
                options={[{ value: '', label: 'Выберите причину' }, ...REASONS]}
              />
            </>
          ) : null}
          <label htmlFor={`${id}-comment`} className="block text-small text-ink">
            Комментарий (необязательно)
          </label>
          <textarea
            id={`${id}-comment`}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            maxLength={BOUNDS.maxFeedbackCommentChars}
            rows={3}
            className="w-full border border-rule-strong bg-sheet p-2 text-small text-ink"
          />
          {error ? (
            <p role="alert" className="text-small text-ink">
              {describeError(error)}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button
              size="sm"
              onClick={() => void submit()}
              disabled={pending || (rating === 'problem' && !reason)}
            >
              {pending ? 'Отправляю…' : 'Отправить отзыв'}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setRating(null)
                setError(null)
              }}
              disabled={pending}
            >
              Отмена
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  )
}
