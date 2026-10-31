import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'

import { describeError, isUnauthorized } from '@/lib/errors'
import { setToken } from '@/lib/token'

import { Button } from './ui'

/**
 * Shown only when `/me` answered 401. In auth mode `off` on loopback there is no token
 * and this screen never appears, so the client does not invent a login step.
 */
export function TokenScreen({ error }: { error?: unknown }) {
  const client = useQueryClient()
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [attempted, setAttempted] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setToken(value.trim() || null)
    setAttempted(true)
    setBusy(true)
    try {
      await client.resetQueries()
    } finally {
      setBusy(false)
    }
  }

  const message =
    error && attempted
      ? isUnauthorized(error)
        ? 'Токен отклонён сервером.'
        : describeError(error)
      : null

  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center px-4">
      <div className="rounded-xl border border-neutral-200 bg-white p-6 shadow-sm">
        <p className="font-mono text-xs uppercase tracking-widest text-neutral-500">ocrrag</p>
        <h1 className="mt-2 text-xl font-semibold">Нужен токен</h1>
        <p className="mt-2 text-sm text-neutral-600">
          API ответил <span className="font-mono">401</span>. Вставьте bearer-токен, который
          настроен на сервере. Он хранится только в этом браузере.
        </p>

        {message ? <p className="mt-3 text-sm text-red-700">{message}</p> : null}

        <form onSubmit={submit} className="mt-5 space-y-3">
          <label className="block text-sm font-medium text-neutral-800" htmlFor="token">
            Токен
          </label>
          <input
            id="token"
            name="token"
            type="password"
            autoComplete="off"
            autoFocus
            value={value}
            onChange={(event) => setValue(event.target.value)}
            className="w-full rounded-md border border-neutral-300 px-3 py-2 font-mono text-sm outline-none focus:border-neutral-900"
            placeholder="вставьте токен"
          />
          <Button type="submit" disabled={busy || value.trim().length === 0} className="w-full">
            {busy ? 'Проверяю…' : 'Войти'}
          </Button>
        </form>

        <p className="mt-4 text-xs text-neutral-500">
          Если сервер запущен с <span className="font-mono">OCRAG_AUTH=off</span> на loopback, этот
          экран означает, что до API доходит другой режим или другой адрес.
        </p>
      </div>
    </main>
  )
}
