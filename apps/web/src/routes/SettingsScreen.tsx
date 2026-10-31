import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'

import { meWith } from '@/api/client'
import { useInfo, useMe } from '@/api/queries'
import { Badge, Button, Card, ErrorNotice, Spinner } from '@/components/ui'
import { describeError, isUnauthorized } from '@/lib/errors'
import { setToken } from '@/lib/token'
import { useToken } from '@/lib/useToken'

function MeCard() {
  const me = useMe()
  if (me.isPending) {
    return (
      <Card title="Права">
        <div className="px-4 py-4">
          <Spinner label="Читаю /me…" />
        </div>
      </Card>
    )
  }
  if (me.isError) {
    return (
      <Card title="Права">
        <div className="px-4 py-4">
          <ErrorNotice error={me.error} onRetry={() => void me.refetch()} />
        </div>
      </Card>
    )
  }
  return (
    <Card
      title="Права"
      actions={
        <Badge tone={me.data.kind === 'local' ? 'green' : 'blue'}>
          {me.data.kind === 'local' ? 'локальный' : 'токен'}
        </Badge>
      }
    >
      <div className="space-y-3 px-4 py-3">
        <p className="text-sm text-neutral-600">
          UI показывает действия по этим областям, а не узнаёт о правах из{' '}
          <span className="font-mono">403</span>.
        </p>
        <ul className="flex flex-wrap gap-2">
          {me.data.scopes.map((scope) => (
            <li key={scope}>
              <Badge tone={scope === '*' ? 'green' : 'neutral'}>
                {scope === '*' ? 'все права' : scope}
              </Badge>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  )
}

function InfoCard() {
  const info = useInfo()
  if (info.isPending) {
    return (
      <Card title="Пайплайн">
        <div className="px-4 py-4">
          <Spinner label="Читаю /info…" />
        </div>
      </Card>
    )
  }
  if (info.isError) {
    return (
      <Card title="Пайплайн">
        <div className="px-4 py-4">
          <ErrorNotice error={info.error} onRetry={() => void info.refetch()} />
        </div>
      </Card>
    )
  }
  return (
    <Card title="Пайплайн">
      <div className="space-y-4 px-4 py-3">
        <dl className="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
          <dt className="text-neutral-500">корпус</dt>
          <dd className="min-w-0 break-words">{info.data.corpus}</dd>
          <dt className="text-neutral-500">версия корпуса</dt>
          <dd className="min-w-0 break-words">{info.data.corpus_version}</dd>
          <dt className="text-neutral-500">namespace</dt>
          <dd className="min-w-0 break-all font-mono text-xs">{info.data.namespace}</dd>
          <dt className="text-neutral-500">pipeline hash</dt>
          <dd className="min-w-0 break-all font-mono text-xs">{info.data.pipeline_hash}</dd>
          <dt className="text-neutral-500">index hash</dt>
          <dd className="min-w-0 break-all font-mono text-xs">{info.data.index_hash}</dd>
        </dl>

        <div>
          <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-neutral-500">
            стадии
          </h3>
          <ul className="divide-y divide-neutral-100 rounded-md border border-neutral-200">
            {info.data.stages.map((stage) => (
              <li
                key={`${stage.port}-${stage.plugin}`}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
              >
                <span className="font-medium">{stage.port}</span>
                <span className="font-mono text-xs text-neutral-600">{stage.plugin}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Card>
  )
}

export function SettingsScreen() {
  const client = useQueryClient()
  const token = useToken()
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const candidate = value.trim()
    if (!candidate) return
    setBusy(true)
    setFailure(null)
    try {
      // A wrong token must not evict the working one: probe first, store only on success.
      await meWith(candidate)
      setToken(candidate)
      setValue('')
      await client.resetQueries()
    } catch (cause) {
      setFailure(isUnauthorized(cause) ? 'Токен отклонён сервером.' : describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  async function clear() {
    setToken(null)
    setFailure(null)
    setBusy(true)
    try {
      await client.resetQueries()
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Настройки</h1>
        <p className="mt-1 text-sm text-neutral-600">
          Токен, права и то, какой пайплайн отвечает на вопросы.
        </p>
      </header>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card
          title="Токен"
          actions={<Badge tone={token ? 'green' : 'neutral'}>{token ? 'задан' : 'не задан'}</Badge>}
        >
          <div className="space-y-3 px-4 py-3">
            <p className="text-sm text-neutral-600">
              Токен хранится в <span className="font-mono">localStorage</span> этого браузера и
              уходит в заголовке <span className="font-mono">Authorization</span>. Cookie и CSRF не
              используются.
            </p>
            <form onSubmit={save} className="flex flex-wrap items-end gap-2">
              <label className="min-w-0 flex-1 text-xs text-neutral-600">
                новый токен
                <input
                  type="password"
                  autoComplete="off"
                  value={value}
                  onChange={(event) => setValue(event.target.value)}
                  className="mt-1 block w-full rounded-md border border-neutral-300 px-2 py-1.5 font-mono text-sm"
                  placeholder="вставьте токен"
                />
              </label>
              <Button type="submit" size="sm" disabled={busy || value.trim().length === 0}>
                Сохранить
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void clear()}
                disabled={busy || !token}
              >
                Сбросить
              </Button>
            </form>
            {failure ? <p className="text-sm text-red-700">{failure}</p> : null}
            <p className="text-xs text-neutral-500">
              Если API запущен в режиме <span className="font-mono">off</span> на loopback, токен не
              нужен: <span className="font-mono">/me</span> вернёт локального пользователя со всеми
              правами.
            </p>
          </div>
        </Card>

        <MeCard />
        <div className="lg:col-span-2">
          <InfoCard />
        </div>
      </div>
    </div>
  )
}
