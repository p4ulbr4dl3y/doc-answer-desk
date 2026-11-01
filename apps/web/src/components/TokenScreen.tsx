import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'

import { meWith } from '@/api/client'
import { describeError, isUnauthorized } from '@/lib/errors'
import { setToken } from '@/lib/token'

import { Button } from './ui'

/**
 * The gate. It appears only when the service rejects the stored credential, so a reader
 * never sees a login step they do not need. The copy talks about a key, not about HTTP:
 * "401" is a fact about the server, not something a person can act on.
 */
export function TokenScreen() {
  const client = useQueryClient()
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const candidate = value.trim()
    if (!candidate) return
    setBusy(true)
    setFailure(null)
    try {
      // Prove the key before storing it: a rejected candidate must leave the field as
      // typed, so the reader can fix a typo instead of retyping the whole secret.
      await meWith(candidate)
      setToken(candidate)
      await client.resetQueries()
    } catch (cause) {
      setFailure(
        isUnauthorized(cause)
          ? 'Ключ не подошёл. Проверьте, что скопировали его целиком.'
          : describeError(cause),
      )
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center px-4 py-8">
      <div className="rounded-panel border border-rule-strong bg-sheet p-6 shadow-sheet">
        <h1 className="font-serif text-heading text-ink">Ключ доступа</h1>
        <p className="mt-2 text-body leading-6 text-ink-soft">
          Чтобы искать по документам и задавать вопросы, нужен ключ. Его выдаёт тот, кто настроил
          приложение.
        </p>

        <form onSubmit={submit} className="mt-5 space-y-3">
          <label className="rule-label block" htmlFor="key">
            Вставьте ключ
          </label>
          <input
            id="key"
            name="key"
            type="password"
            autoComplete="off"
            spellCheck={false}
            autoFocus
            value={value}
            onChange={(event) => setValue(event.target.value)}
            className="field bg-paper font-mono"
            placeholder="ключ доступа"
            aria-describedby={failure ? 'key-error' : undefined}
            aria-invalid={failure ? true : undefined}
          />
          {failure ? (
            <p id="key-error" role="alert" className="text-small text-rust">
              {failure}
            </p>
          ) : null}
          <Button type="submit" disabled={busy || value.trim().length === 0} className="w-full">
            {busy ? 'Проверяю…' : 'Продолжить'}
          </Button>
        </form>

        <p className="mt-4 border-t border-rule pt-3 text-caption leading-5 text-ink-faint">
          Ключ хранится только в этом браузере и отправляется только вместе с запросами. Приложение
          не показывает действия, на которые у ключа нет прав.
        </p>
      </div>
    </main>
  )
}
