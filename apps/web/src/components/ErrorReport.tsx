import { useId, useState } from 'react'

import { client, send } from '@/api/client'
import { feedbackAvailability } from '@/api/feedback'
import { ApiError, describeError } from '@/lib/errors'
import { BOUNDS } from '@/lib/wire'

/** Never send a diagnostic until the reader has seen and confirmed its contents. */
export function ErrorReport({ error }: { error: unknown }) {
  const id = useId()
  const [opened, setOpened] = useState(false)
  const [available, setAvailable] = useState<boolean | null>(null)
  const [comment, setComment] = useState('')
  const [pending, setPending] = useState(false)
  const [sent, setSent] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)
  const api = error instanceof ApiError ? error : null
  const category = !api
    ? 'client'
    : api.status === 0
      ? 'network'
      : api.status >= 500 || api.status === 200
        ? 'server'
        : 'client'
  const categoryLabel = { network: 'связь', server: 'сервер', client: 'приложение' }[category]
  const status = api && api.status >= 100 && api.status <= 599 ? api.status : null
  const requestId = api?.requestId && /^[0-9a-f]{16}$/.test(api.requestId) ? api.requestId : null

  async function open() {
    setOpened(true)
    try {
      setAvailable((await feedbackAvailability()).available)
    } catch {
      setAvailable(false)
    }
  }
  async function submit() {
    setPending(true)
    setFailure(null)
    try {
      await send(
        client.POST('/v1/error-reports', {
          body: {
            category,
            status,
            request_id: requestId,
            comment,
            consent: true,
          },
        }),
      )
      setSent(true)
      setOpened(false)
    } catch (cause) {
      setFailure(cause)
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="mt-3 text-small">
      {sent ? <p role="status">Сообщение отправлено</p> : null}
      {!opened && !sent ? (
        <button type="button" className="underline" onClick={() => void open()}>
          Сообщить об ошибке
        </button>
      ) : null}
      {opened && available === null ? <p>Проверяем доступность…</p> : null}
      {opened && available === false ? (
        <div>
          <p>Отправка сейчас недоступна. Попробуйте позже.</p>
          <button
            type="button"
            className="underline"
            onClick={() => {
              setAvailable(null)
              void open()
            }}
          >
            Проверить снова
          </button>
          {' · '}
          <button type="button" className="underline" onClick={() => setOpened(false)}>
            Закрыть
          </button>
        </div>
      ) : null}
      {opened && available ? (
        <div className="space-y-2">
          <p>
            Проверяющий получит категорию ошибки, код HTTP и идентификатор запроса, если они
            доступны, а также ваш комментарий. Вопросы, документы и технический текст ошибки
            автоматически не передаются. Не указывайте в комментарии секреты и личные данные.
            Сообщение не связано с диалогом и не удаляется вместе с ним; его удаляет проверяющий.
          </p>
          <p>
            Категория: {categoryLabel}; код HTTP: {status ?? 'нет'}; идентификатор:{' '}
            {requestId ?? 'нет'}
          </p>
          <label htmlFor={id} className="block">
            Комментарий (необязательно)
          </label>
          <textarea
            id={id}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            maxLength={BOUNDS.maxFeedbackCommentChars}
            rows={3}
            className="w-full border border-rule-strong bg-sheet p-2 text-small text-ink"
          />
          {failure ? <p role="alert">{describeError(failure)}</p> : null}
          <div className="flex gap-3">
            <button
              type="button"
              className="underline"
              disabled={pending}
              onClick={() => void submit()}
            >
              {pending ? 'Отправляю…' : 'Отправить сообщение'}
            </button>
            <button
              type="button"
              className="underline"
              disabled={pending}
              onClick={() => setOpened(false)}
            >
              Отмена
            </button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
