import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { meWith } from '@/api/client'
import { refreshSession } from '@/lib/session'
import { describeError, isUnauthorized } from '@/lib/errors'
import { setToken } from '@/lib/token'

import { Button, Card, IconButton } from './ui'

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
  // A key is pasted, and a paste that lost its tail looks exactly like a wrong key. Revealing
  // the field is how a reader checks the paste without leaving the product.
  const [revealed, setRevealed] = useState(false)
  const field = useRef<HTMLInputElement>(null)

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
      const sessionToken = await refreshSession(candidate)
      if (!sessionToken) {
        throw new Error('Ключ больше не действует')
      }
      setToken(sessionToken)
      await client.resetQueries()
    } catch (cause) {
      setFailure(
        isUnauthorized(cause)
          ? 'Ключ не подошёл. Проверьте, что скопировали его целиком.'
          : describeError(cause),
      )
      // Back into the field, not on the button: the next thing the reader does is fix the
      // key, and a caret in the button would make them aim again.
      field.current?.focus()
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center px-4 py-8">
      <Card className="p-6 shadow-sheet">
        <h1 className="font-serif text-heading text-ink">Ключ доступа</h1>

        {/* One field, one title: a field label here said "Вставьте ключ", the placeholder
            said "ключ доступа", and the title said it a third time within forty pixels.
            The placeholder names the field, the accessible name keeps the label. */}
        <form onSubmit={submit} className="mt-4 space-y-3">
          <div className="relative">
            <input
              ref={field}
              type={revealed ? 'text' : 'password'}
              autoComplete="off"
              spellCheck={false}
              autoFocus
              value={value}
              onChange={(event) => setValue(event.target.value)}
              aria-label="Ключ доступа"
              className="field bg-paper pr-11 font-mono"
              placeholder="Вставьте ключ"
              aria-describedby={failure ? 'key-error' : undefined}
              aria-invalid={failure ? true : undefined}
            />
            {/* Only once there is something to check: an empty field has no paste to doubt. */}
            {value.length > 0 ? (
              <IconButton
                icon={revealed ? 'eyeOff' : 'eye'}
                label={revealed ? 'Скрыть' : 'Показать'}
                title={revealed ? 'Скрыть ключ доступа' : 'Показать ключ доступа'}
                pressed={revealed}
                onClick={() => {
                  setRevealed((current) => !current)
                  field.current?.focus()
                }}
                className="absolute right-0 top-1/2 -translate-y-1/2"
              />
            ) : null}
          </div>
          {failure ? (
            <p id="key-error" role="alert" className="text-small text-rust">
              {failure}
            </p>
          ) : null}
          <Button type="submit" disabled={busy || value.trim().length === 0} className="w-full">
            {busy ? 'Проверяю…' : 'Войти по ключу'}
          </Button>
        </form>

        {/* One fact, and it is the one thing the screen cannot show: where a key comes
            from. "Хранится в этом браузере, уходит только с запросами" used to sit here -
            a promise about the server that nobody can check from this screen, and a
            storage note for a doubt nobody has voiced yet. The exit lives in the key menu,
            which is where that note would arrive on time. */}
        <p className="mt-4 text-caption leading-5 text-ink-faint">
          Ключ выдаёт тот, кто настроил приложение.
        </p>
      </Card>
    </main>
  )
}
