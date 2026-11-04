import { useId, useState } from 'react'

import {
  can,
  useCreateKey,
  useKeys,
  useMe,
  useRevokeKey,
  useRotateKey,
  useUpdateKey,
} from '@/api/queries'
import type { KeyView } from '@/api/types'
import { ActionsMenu } from '@/components/ActionsMenu'
import { ConfirmInline } from '@/components/ConfirmInline'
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
  DEFAULT_SCOPES,
  EXPIRY_HORIZON_DAYS,
  SCOPE_CHOICES,
  createdLabel,
  expiryFrom,
  lastUsedLabel,
  rightsLabel,
  sortKeys,
  stateLabel,
  summaryLine,
  usageLine,
} from '@/lib/access'
import type { ExpiryChoice, Scope } from '@/lib/access'
import { describeError } from '@/lib/errors'
import { useCopy } from '@/hooks/useCopy'
import { usePageTitle } from '@/hooks/usePageTitle'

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
/**
 * The row's geometry, written once: the heading and the cells are the same six columns, and
 * two copies of that list drift the first time a column changes.
 */
const COLUMNS = 'md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_6.5rem_7rem_7rem_2.25rem]'

export function AccessScreen() {
  usePageTitle('Доступ')
  const me = useMe()
  const admin = can(me.data, 'keys:admin')
  const keys = useKeys(admin)
  const create = useCreateKey()
  const update = useUpdateKey()
  const rotate = useRotateKey()
  const revoke = useRevokeKey()

  const nameId = useId()
  const [name, setName] = useState('')
  const [scopes, setScopes] = useState<readonly Scope[]>(DEFAULT_SCOPES)
  const [expiry, setExpiry] = useState<ExpiryChoice>('never')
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
  // The open confirmation owns the failure of its own act; an older error from another
  // mutation is not news about this row and was already cleared by `resetErrors`.
  const confirmError =
    confirm?.kind === 'rotate' ? rotate.error : confirm?.kind === 'revoke' ? revoke.error : null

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
      { name: trimmed, scopes: [...scopes], expires_at: expiryFrom(expiry) },
      {
        onSuccess: (created) => {
          // The form empties and the secret takes its place: one thing to read at a time,
          // and the key cannot be made twice by an impatient second click.
          setName('')
          setScopes(DEFAULT_SCOPES)
          setExpiry('never')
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
                  {(
                    [
                      ['never', 'Бессрочно'],
                      ['90d', `${EXPIRY_HORIZON_DAYS} дней`],
                    ] as const
                  ).map(([value, label]) => (
                    <label key={value} className="flex items-center gap-2 text-small text-ink-soft">
                      <Radio
                        name="expiry"
                        checked={expiry === value}
                        onChange={() => setExpiry(value)}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </fieldset>
            </div>

            <fieldset className="space-y-2 md:col-start-2 md:row-span-2 md:row-start-1">
              <legend className="pb-1.5 text-small text-ink-soft">Права</legend>
              {/* One column, in the order the rights grow: what a key reads, what it
                  changes, and then the right that hands out other keys. */}
              {otherScopes.map((choice) => (
                <label key={choice.value} className="flex items-start gap-2">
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
                <label className="flex items-start gap-2 border-t border-rule pt-2">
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
                  setExpiry('never')
                }}
              >
                Отмена
              </Button>
              {/* A disabled button that does not say why reads as a bug. */}
              {scopes.length === 0 ? (
                <span className="text-caption text-ink-faint">Отметьте хотя бы одно право.</span>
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
                className={`hidden gap-3 border-b border-rule pb-1.5 text-caption text-ink-faint md:grid ${COLUMNS}`}
              >
                <span>Имя</span>
                <span>Права</span>
                <span>Создан</span>
                <span>Последний раз</span>
                <span>Состояние</span>
                <span className="sr-only">Действия</span>
              </div>
              <ul>
                {rows.map((key) => {
                  const dead = key.status === 'revoked'
                  const usage = usageLine(key.usage)
                  return (
                    <li key={key.id} className="border-b border-rule">
                      <div
                        className={`grid grid-cols-[minmax(0,1fr)_2.75rem] items-start gap-x-3 py-2.5 md:items-center ${COLUMNS}`}
                      >
                        <div className="min-w-0 md:col-start-1 md:row-start-1">
                          {renaming?.id === key.id ? (
                            <>
                              <form
                                className="flex items-center gap-1"
                                onSubmit={(event) => {
                                  event.preventDefault()
                                  const value = renaming.value.trim()
                                  if (!value) return
                                  resetErrors()
                                  update.mutate(
                                    { keyId: key.id, body: { name: value } },
                                    { onSuccess: () => setRenaming(null) },
                                  )
                                }}
                              >
                                <input
                                  autoFocus
                                  value={renaming.value}
                                  aria-label={`Имя ключа «${key.name}»`}
                                  onChange={(event) =>
                                    setRenaming({ id: key.id, value: event.target.value })
                                  }
                                  onKeyDown={(event) => {
                                    if (event.key === 'Escape') setRenaming(null)
                                  }}
                                  className="field min-h-11 min-w-0 flex-1 md:min-h-8"
                                />
                                <Button type="submit" size="sm" disabled={update.isPending}>
                                  Сохранить
                                </Button>
                                <Button variant="ghost" size="sm" onClick={() => setRenaming(null)}>
                                  Отмена
                                </Button>
                              </form>
                              {update.isError ? (
                                <p role="alert" className="mt-1 text-caption text-rust">
                                  {describeError(update.error)}
                                </p>
                              ) : null}
                            </>
                          ) : (
                            <>
                              {/* A key that no longer works is set in the faint ink: the row
                                says so before the word "отозван" is reached. */}
                              <p
                                title={key.name}
                                className={`truncate text-body ${dead ? 'text-ink-faint' : 'text-ink'}`}
                              >
                                {key.name}
                              </p>
                              {usage ? (
                                <p className="hidden text-caption text-ink-faint md:block">
                                  {usage}
                                </p>
                              ) : null}
                            </>
                          )}
                          {/* The phone has no columns, so the same facts sit under the name as
                            captions - inside the cell, not across grid rows, or the 40px
                            menu button would set the height of the name's row and leave a
                            hole under it. */}
                          <p className="text-caption text-ink-faint md:hidden">
                            {rightsLabel(key.scopes)}
                          </p>
                          {/* The four facts the row calls its own: issued, last worked,
                            still works. The phone has no columns, so the same four stand
                            here - the issue date included, or the phone would read three. */}
                          <p className="numeric font-mono text-caption text-ink-faint md:hidden">
                            {createdLabel(key)} · {lastUsedLabel(key.last_used_at)} ·{' '}
                            {stateLabel(key)}
                            {usage ? ` · ${usage}` : ''}
                          </p>
                        </div>
                        {/* Desktop reads the four facts as columns under their headings; the
                          phone reads the same facts as two captions. One markup, two
                          geometries - each cell named so the grid does not have to guess
                          where it goes. */}
                        <p className="hidden text-small text-ink-soft md:col-start-2 md:row-start-1 md:block">
                          {rightsLabel(key.scopes)}
                        </p>
                        <p className="numeric hidden whitespace-nowrap font-mono text-small text-ink-soft md:col-start-3 md:row-start-1 md:block">
                          {createdLabel(key)}
                        </p>
                        <p className="numeric hidden whitespace-nowrap font-mono text-small text-ink-soft md:col-start-4 md:row-start-1 md:block">
                          {lastUsedLabel(key.last_used_at)}
                        </p>
                        <p className="numeric hidden whitespace-nowrap font-mono text-small text-ink-soft md:col-start-5 md:row-start-1 md:block">
                          {stateLabel(key)}
                        </p>
                        <div className="col-start-2 row-start-1 justify-self-end md:col-start-6 md:row-start-1">
                          {key.status === 'revoked' ? null : (
                            <ActionsMenu
                              label={`Действия с ключом «${key.name}»`}
                              items={[
                                {
                                  label: 'Переименовать',
                                  onSelect: () => {
                                    resetErrors()
                                    setRenaming({ id: key.id, value: key.name })
                                  },
                                },
                                {
                                  label: 'Новый секрет',
                                  onSelect: () => {
                                    resetErrors()
                                    setConfirm({ kind: 'rotate', key })
                                  },
                                },
                                {
                                  label: 'Отозвать',
                                  danger: true,
                                  onSelect: () => {
                                    resetErrors()
                                    setConfirm({ kind: 'revoke', key })
                                  },
                                },
                              ]}
                            />
                          )}
                        </div>
                      </div>

                      {/* The second step stands under the row it is about: a band under a
                          long table answers a click the reader made somewhere above the
                          fold, and reads as nothing having happened. */}
                      {confirm?.key.id === key.id ? (
                        <section
                          aria-label={confirm.kind === 'rotate' ? 'Смена секрета' : 'Отзыв ключа'}
                          className="space-y-2 border-t border-rule-strong py-3"
                        >
                          <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
                            <p className="text-small text-ink-soft">
                              {confirm.kind === 'rotate'
                                ? `Новый секрет для «${confirm.key.name}». Прежний перестанет работать сразу, диалоги останутся.`
                                : `«${confirm.key.name}» перестанет работать сразу, без возврата. Диалоги и журнал останутся.`}
                            </p>
                            {/* 8px, not 4: two bordered buttons closer than that read as one
                                control split in two, and the safe choice must not look like
                                half of the dangerous one. */}
                            <div className="flex shrink-0 gap-2">
                              <ConfirmInline
                                actionLabel={
                                  confirm.kind === 'rotate' ? 'Сменить секрет' : 'Отозвать'
                                }
                                variant={confirm.kind === 'rotate' ? 'primary' : 'danger'}
                                busy={rotate.isPending || revoke.isPending}
                                onCancel={() => setConfirm(null)}
                                onConfirm={() => {
                                  const { kind, key: target } = confirm
                                  resetErrors()
                                  if (kind === 'rotate') {
                                    rotate.mutate(target.id, {
                                      onSuccess: (result) => {
                                        setConfirm(null)
                                        setSecret({ name: result.key.name, value: result.secret })
                                        setCreating(true)
                                      },
                                    })
                                  } else {
                                    revoke.mutate(target.id, { onSuccess: () => setConfirm(null) })
                                  }
                                }}
                              />
                            </div>
                          </div>
                          {confirmError ? (
                            <ErrorNotice error={confirmError} title="Ключ не сохранён" />
                          ) : null}
                        </section>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
