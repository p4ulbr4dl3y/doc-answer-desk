import { useId, useState } from 'react'

import {
  can,
  useCreateKey,
  useKeys,
  useMe,
  usePipeline,
  useRevokeKey,
  useRotateKey,
  useUpdateKey,
} from '@/api/queries'
import type { KeyView } from '@/api/types'
import {
  Button,
  Checkbox,
  EmptyState,
  ErrorNotice,
  PageHeader,
  Radio,
  Skeleton,
} from '@/components/ui'
import {
  DEFAULT_KEY_TTL,
  DEFAULT_SCOPES,
  SCOPE_CHOICES,
  expiryFrom,
  expiryPresets,
  sortKeys,
  summaryLine,
} from '@/lib/access'
import type { ExpiryChoice, Scope } from '@/lib/access'
import { useCopy } from '@/hooks/useCopy'
import { usePageTitle } from '@/hooks/usePageTitle'

import { KeyRow } from './access/KeyRow'
import { COLUMNS } from './access/columns'

/**
 * A table and, behind one word, the form that adds a row to it.
 *
 * The list answers the screen's question - who may come in, and is there anyone here who
 * should not - and it is therefore the first thing on the page and the only thing that is
 * always open. Issuing a key is a rare act; it gets a trigger under the list, not a
 * four-hundred-pixel form between the reader and the answer.
 *
 * There is no journal here. The audit trail is a file the API appends to, and a global tail
 * of it answered the wrong question: an administrator wondering about a key asks what
 * happened to *that* key, not what happened to everyone. The facts that question needs -
 * when it was issued, when it last worked, what it did, whether it still works - are in the
 * row itself.
 *
 * The one thing this screen can never show is a secret. The API returns it exactly once, in
 * the response that mints it, so the reveal is the only copy that will ever exist and it
 * says so.
 */
export function AccessScreen() {
  usePageTitle('Доступ')
  const me = useMe()
  const admin = can(me.data, 'keys:admin')
  const keys = useKeys(admin)
  // The lifetime ceiling belongs to the deployment (`OCRAG_KEYS_MAX_TTL_DAYS`), so the
  // presets come from `/v1/info`; before it answers, the generated constants stand in.
  const pipeline = usePipeline()
  const ttl = pipeline.data?.key_ttl ?? DEFAULT_KEY_TTL
  const presets = expiryPresets(ttl)
  const create = useCreateKey()
  const update = useUpdateKey()
  const rotate = useRotateKey()
  const revoke = useRevokeKey()

  const nameId = useId()
  const [name, setName] = useState('')
  const [scopes, setScopes] = useState<readonly Scope[]>(DEFAULT_SCOPES)
  const [expiry, setExpiry] = useState<ExpiryChoice>('default')
  const [secret, setSecret] = useState<{ name: string; value: string } | null>(null)
  const { state: copyState, copy } = useCopy()
  const [creating, setCreating] = useState(false)
  const [confirm, setConfirm] = useState<{ kind: 'rotate' | 'revoke'; key: KeyView } | null>(null)
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(null)

  if (me.isError) {
    return (
      <ErrorNotice error={me.error} title="Доступ недоступен" onRetry={() => void me.refetch()} />
    )
  }

  // The navigation entry only appears for a key that manages keys; a reader who typed the
  // address anyway is told why, next to nothing else.
  if (me.data && !admin) {
    return (
      <EmptyState title="Раздел недоступен" titleAs="h1">
        Ключи выдаёт тот, у кого есть право управлять доступом.
      </EmptyState>
    )
  }

  const rows = sortKeys(keys.data?.keys ?? [])
  const summary = summaryLine(rows, keys.data?.stale ?? 0)
  // One failed write is one message, next to the control that sent it. A shared
  // `create.error ?? revoke.error` kept the first failure on screen and let it speak for a
  // later, unrelated action; every new mutation clears the others before it starts.
  function resetErrors() {
    create.reset()
    update.reset()
    rotate.reset()
    revoke.reset()
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = name.trim()
    if (!trimmed || scopes.length === 0) return
    resetErrors()
    create.mutate(
      { name: trimmed, scopes: [...scopes], expires_at: expiryFrom(expiry, ttl) },
      {
        onSuccess: (created) => {
          // The form empties and the secret takes its place: one thing to read at a time,
          // and the key cannot be made twice by an impatient second click.
          setName('')
          setScopes(DEFAULT_SCOPES)
          setExpiry('default')
          setSecret({ name: created.key.name, value: created.secret })
        },
      },
    )
  }

  function toggleScope(scope: Scope, checked: boolean) {
    setScopes((current) =>
      checked ? [...current, scope] : current.filter((value) => value !== scope),
    )
  }

  const otherScopes = SCOPE_CHOICES.filter((choice) => choice.value !== 'keys:admin')
  const adminScope = SCOPE_CHOICES.find((choice) => choice.value === 'keys:admin')

  return (
    // The same work-screen column as the queue: a five-column table of ten-character cells
    // does not need 1240px, and a narrow block must not stretch the canvas (ADR-0049).
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Доступ"
        description={
          /* In the mode that asks for no key at all, the note about that is the one fact
             the rows cannot carry. Otherwise the line is the count of what is below it. */
          me.data?.kind === 'local'
            ? 'Приложение открыто локально и ключа не спрашивает. Ключи понадобятся, когда его откроют по сети.'
            : (summary ?? undefined)
        }
        /* Issuing a key is the screen's action, so it stands in the screen's head — and it
           is gone while the form is open, because two controls for one act is one too many.
           Filled on the first run, quiet afterwards: with a list to read, the list is the
           answer and the button is not the point. */
        actions={
          creating || secret ? null : (
            <Button
              variant={rows.length === 0 ? 'primary' : 'secondary'}
              onClick={() => {
                resetErrors()
                setCreating(true)
              }}
            >
              Новый ключ
            </Button>
          )
        }
      />

      {/* The form and the secret stand above the list, next to the button that opened them:
          a form that appears under a long table is a button that seems to do nothing. */}
      {secret ? (
        <section className="space-y-3 border-b border-rule pb-5">
          <div className="space-y-1.5">
            <h2 className="font-serif text-title-sm text-ink">Секрет ключа «{secret.name}»</h2>
            <p className="text-small text-ink-soft">
              Показывается один раз. Передайте тому, кому выдан ключ.
            </p>
          </div>
          {/* The secret is a line of data, not a form: two rules across the page, no box.
              `break-all` because a 48-character secret must wrap inside the column instead
              of pushing the page sideways on a phone. */}
          <code className="block w-full break-all border-y border-rule-strong py-3 font-mono text-body text-ink">
            {secret.value}
          </code>
          <div className="flex flex-wrap items-center gap-2">
            {/* Filled, because copying the secret is the act this screen exists for;
                dismissing it is the quieter of the two. */}
            <Button size="sm" onClick={() => void copy(secret.value)}>
              {copyState === 'copied'
                ? 'Скопировано'
                : copyState === 'failed'
                  ? 'Не скопировалось'
                  : 'Скопировать'}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setSecret(null)
                setCreating(false)
              }}
            >
              Готово
            </Button>
            <span aria-live="polite" className="sr-only">
              {copyState === 'copied' ? 'Секрет скопирован' : ''}
            </span>
          </div>
        </section>
      ) : creating ? (
        <section className="space-y-4 border-b border-rule pb-5">
          <h2 className="font-serif text-title-sm text-ink">Новый ключ</h2>
          {/* Two columns on a desktop: what the key is and the act on one side, what it may
              do on the other. The rights block is the tall one, so it sets the rows; each
              side keeps its own rhythm inside them. */}
          <form className="grid gap-4 md:grid-cols-2 md:gap-x-8" onSubmit={submit}>
            <div className="space-y-4">
              <div className="space-y-1.5">
                <label htmlFor={nameId} className="block text-small text-ink-soft">
                  Имя
                </label>
                <input
                  id={nameId}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Анна П."
                  autoComplete="off"
                  /* A name is a word or two: an input the width of half the screen
                     invites a sentence, and reads as the largest field on the page. */
                  className="field w-full max-w-sm"
                />
              </div>

              <fieldset className="space-y-1.5">
                <legend className="pb-1.5 text-small text-ink-soft">Срок</legend>
                <div className="flex flex-wrap gap-x-5 gap-y-2">
                  {presets.map(({ choice, days }) => (
                    <label
                      key={choice}
                      className="flex min-h-11 items-center gap-2 text-small text-ink-soft md:min-h-0"
                    >
                      <Radio
                        name="expiry"
                        checked={expiry === choice}
                        onChange={() => setExpiry(choice)}
                      />
                      {/* The unit belongs to the row: two lines of «дней» under one «Срок»
                          say it twice. A preset is the number and the one word. */}
                      <span className="numeric">{days}</span> дней
                    </label>
                  ))}
                </div>
              </fieldset>
            </div>

            {/* The button that submits this form is disabled until one right is chosen,
                and a disabled button that does not say why reads as a bug: the reason is
                attached to the group it is about, not left standing beside it. */}
            <fieldset
              aria-describedby={scopes.length === 0 ? 'scopes-needed' : undefined}
              className="space-y-2 md:col-start-2 md:row-span-2 md:row-start-1"
            >
              <legend className="pb-1.5 text-small text-ink-soft">Права</legend>
              {/* One column, in the order the rights grow: what a key reads, what it
                  changes, and then the right that hands out other keys. */}
              {otherScopes.map((choice) => (
                <label key={choice.value} className="flex min-h-11 items-start gap-2 md:min-h-0">
                  <Checkbox
                    checked={scopes.includes(choice.value)}
                    onChange={(next) => toggleScope(choice.value, next)}
                  />
                  <span className="min-w-0">
                    <span className="block text-small text-ink">{choice.label}</span>
                    {choice.detail ? (
                      <span className="block text-caption text-ink-faint">{choice.detail}</span>
                    ) : null}
                  </span>
                </label>
              ))}
              {/* The one right that can mint keys is not a sixth checkbox in a row of
                  five: a line, and a sentence that names what it gives away. */}
              {adminScope ? (
                <label className="flex min-h-11 items-start gap-2 border-t border-rule pt-2 md:min-h-0">
                  <Checkbox
                    checked={scopes.includes('keys:admin')}
                    onChange={(next) => toggleScope('keys:admin', next)}
                  />
                  <span className="min-w-0">
                    <span className="block text-small text-ink">{adminScope.label}</span>
                    <span className="block text-caption text-ink-faint">{adminScope.detail}</span>
                  </span>
                </label>
              ) : null}
            </fieldset>

            {/* Under the fields it submits, not pinned to the bottom of the tall rights
                column: an aligned bottom edge is worth less than a button 130px below the
                field it belongs to. */}
            <div className="flex flex-wrap items-center gap-2 md:col-start-1 md:row-start-2 md:self-start">
              <Button
                type="submit"
                disabled={!name.trim() || scopes.length === 0 || create.isPending}
              >
                Создать ключ
              </Button>
              <Button
                variant="ghost"
                onClick={() => {
                  setCreating(false)
                  setName('')
                  setScopes(DEFAULT_SCOPES)
                  setExpiry('default')
                }}
              >
                Отмена
              </Button>
              {/* A disabled button that does not say why reads as a bug. */}
              {scopes.length === 0 ? (
                <span id="scopes-needed" className="text-caption text-ink-faint">
                  Отметьте хотя бы одно право.
                </span>
              ) : null}
            </div>
          </form>
          {create.isError ? <ErrorNotice error={create.error} title="Ключ не сохранён" /> : null}
        </section>
      ) : null}

      {keys.isPending ? (
        <Skeleton rows={3} />
      ) : keys.isError ? (
        <ErrorNotice
          error={keys.error}
          title="Список ключей не получен"
          onRetry={() => void keys.refetch()}
        />
      ) : (
        <section className="space-y-3">
          {rows.length === 0 ? (
            <p className="text-body text-ink-soft">Ключей пока нет.</p>
          ) : (
            <div>
              {/* Sentence case, not tracked caps: a column heading is a word to glance at,
                  and the five of them set in mono caps out-shouted the keys under them. */}
              <div
                className={`hidden gap-x-3 border-b border-rule pb-1.5 text-caption text-ink-faint md:grid ${COLUMNS}`}
              >
                <span>Имя</span>
                <span>Права</span>
                <span>Создан</span>
                <span>Последний раз</span>
                <span>Состояние</span>
                <span className="sr-only">Действия</span>
              </div>
              <ul>
                {rows.map((key) => (
                  <KeyRow
                    key={key.id}
                    row={key}
                    renaming={renaming}
                    onRename={setRenaming}
                    confirm={confirm}
                    onConfirm={setConfirm}
                    onSecret={setSecret}
                    resetErrors={resetErrors}
                    update={update}
                    rotate={rotate}
                    revoke={revoke}
                  />
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
