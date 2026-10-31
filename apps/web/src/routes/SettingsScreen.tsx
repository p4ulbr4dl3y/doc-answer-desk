import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'

import { meWith } from '@/api/client'
import { useInfo, useMe } from '@/api/queries'
import { Badge, Button, Card, ErrorNotice, Spinner } from '@/components/ui'
import { describeError, isUnauthorized } from '@/lib/errors'
import { setToken } from '@/lib/token'
import { useToken } from '@/lib/useToken'

const SCOPE_LABELS: Record<string, string> = {
  '*': 'все действия',
  ask: 'задавать вопросы',
  search: 'искать по корпусу',
  ingest: 'добавлять документы',
  'sessions:read': 'читать сохранённые диалоги',
}

function scopeLabel(scope: string): string {
  return SCOPE_LABELS[scope] ?? scope
}

function AccessCard() {
  const me = useMe()
  if (me.isPending) {
    return (
      <Card title="Доступ">
        <div className="px-4 py-4">
          <Spinner label="Проверяю доступ…" />
        </div>
      </Card>
    )
  }
  if (me.isError) {
    return (
      <Card title="Доступ">
        <div className="px-4 py-4">
          <ErrorNotice error={me.error} onRetry={() => void me.refetch()} />
        </div>
      </Card>
    )
  }
  return (
    <Card
      title="Что можно делать"
      actions={
        <Badge tone={me.data.kind === 'local' ? 'green' : 'blue'}>
          {me.data.kind === 'local' ? 'полный доступ' : 'ключ доступа'}
        </Badge>
      }
    >
      <ul className="divide-y divide-neutral-100">
        {me.data.scopes.map((scope) => (
          <li key={scope} className="flex items-center gap-2 px-4 py-2 text-sm text-neutral-800">
            <span aria-hidden="true" className="text-emerald-600">
              ✓
            </span>
            {scopeLabel(scope)}
          </li>
        ))}
      </ul>
      <p className="border-t border-neutral-100 px-4 py-2 text-xs text-neutral-500">
        Недоступные действия скрыты: приложение не показывает кнопку, которая всё равно вернёт
        отказ.
      </p>
    </Card>
  )
}

function AboutCard() {
  const info = useInfo()
  if (info.isPending) {
    return (
      <Card title="О системе">
        <div className="px-4 py-4">
          <Spinner label="Загружаю сведения…" />
        </div>
      </Card>
    )
  }
  if (info.isError) {
    return (
      <Card title="О системе">
        <div className="px-4 py-4">
          <ErrorNotice error={info.error} onRetry={() => void info.refetch()} />
        </div>
      </Card>
    )
  }
  return (
    <Card title="О системе">
      <div className="space-y-4 px-4 py-3">
        <dl className="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
          <dt className="text-neutral-500">корпус</dt>
          <dd className="min-w-0 break-words">{info.data.corpus}</dd>
          <dt className="text-neutral-500">версия</dt>
          <dd className="min-w-0 break-words">{info.data.corpus_version}</dd>
        </dl>

        <details className="rounded-md border border-neutral-200">
          <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-neutral-800">
            Как устроен поиск
          </summary>
          <ol className="divide-y divide-neutral-100 border-t border-neutral-200">
            {info.data.stages.map((stage, index) => (
              <li
                key={`${stage.port}-${stage.plugin}`}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
              >
                <span className="text-neutral-500">
                  {index + 1}. {STAGE_LABELS[stage.port] ?? stage.port}
                </span>
                <span className="font-mono text-xs text-neutral-500">{stage.plugin}</span>
              </li>
            ))}
          </ol>
        </details>

        <details className="rounded-md border border-neutral-200">
          <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-neutral-800">
            Технические детали
          </summary>
          <dl className="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-2 border-t border-neutral-200 px-3 py-3 text-xs">
            <dt className="text-neutral-500">namespace</dt>
            <dd className="min-w-0 break-all font-mono">{info.data.namespace}</dd>
            <dt className="text-neutral-500">pipeline</dt>
            <dd className="min-w-0 break-all font-mono">{info.data.pipeline_hash}</dd>
            <dt className="text-neutral-500">index</dt>
            <dd className="min-w-0 break-all font-mono">{info.data.index_hash}</dd>
          </dl>
        </details>
      </div>
    </Card>
  )
}

const STAGE_LABELS: Record<string, string> = {
  connector: 'источники документов',
  ocr: 'распознавание текста',
  chunker: 'разбиение на фрагменты',
  embedder: 'векторное представление',
  store: 'хранилище',
  reranker: 'отбор лучших фрагментов',
  answerer: 'формулировка ответа',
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
      // A wrong key must not evict the working one: probe first, store only on success.
      await meWith(candidate)
      setToken(candidate)
      setValue('')
      await client.resetQueries()
    } catch (cause) {
      setFailure(isUnauthorized(cause) ? 'Ключ не подошёл.' : describeError(cause))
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
        <p className="mt-1 text-sm text-neutral-600">Доступ к корпусу и сведения о системе.</p>
      </header>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card
          title="Ключ доступа"
          actions={<Badge tone={token ? 'green' : 'neutral'}>{token ? 'задан' : 'не задан'}</Badge>}
        >
          <div className="space-y-3 px-4 py-3">
            <p className="text-sm text-neutral-600">
              Ключ хранится только в этом браузере. Смените его, если получили новый.
            </p>
            <form onSubmit={save} className="flex flex-wrap items-end gap-2">
              <label className="w-full min-w-0 text-xs text-neutral-600 sm:w-auto sm:flex-1">
                новый ключ
                <input
                  type="password"
                  autoComplete="off"
                  value={value}
                  onChange={(event) => setValue(event.target.value)}
                  className="mt-1 block min-h-11 w-full rounded-md border border-neutral-300 px-2 font-mono text-sm"
                  placeholder="вставьте ключ"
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
                Забыть
              </Button>
            </form>
            {failure ? <p className="text-sm text-red-700">{failure}</p> : null}
          </div>
        </Card>

        <AccessCard />
        <div className="lg:col-span-2">
          <AboutCard />
        </div>
      </div>
    </div>
  )
}
