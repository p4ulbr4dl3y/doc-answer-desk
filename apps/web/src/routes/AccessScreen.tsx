import { useId, useState } from 'react'

import {
  can,
  useCreateKey,
  useKeyAudit,
  useKeys,
  useMe,
  useRevokeKey,
  useRotateKey,
  useUpdateKey,
} from '@/api/queries'
import type { KeyView } from '@/api/types'
import { ActionsMenu } from '@/components/ActionsMenu'
import { Button, EmptyState, ErrorNotice, PageHeader, Skeleton } from '@/components/ui'
import {
  DEFAULT_SCOPES,
  EXPIRY_HORIZON_DAYS,
  SCOPE_CHOICES,
  auditLine,
  expiryFrom,
  lastUsedLabel,
  rightsLabel,
  sortKeys,
  stateLabel,
  staleLine,
  usageLine,
} from '@/lib/access'
import type { ExpiryChoice, Scope } from '@/lib/access'
import { copyText } from '@/lib/clipboard'
import { usePageTitle } from '@/lib/title'

/**
 * Who may come in, under what name, and until when.
 *
 * The screen has one subject and three jobs, in the order they appear: the list of keys
 * (which answers "does this person still work here"), the form that makes one, and the
 * journal that says who did what. There is no detail page and no modal: a key has four
 * facts, and a second screen for four facts is a place to get lost.
 *
 * The one thing this screen can never show is a secret. The API returns it exactly once,
 * in the response that mints it, so the reveal below is the only copy that will ever exist
 * and it says so.
 */
export function AccessScreen() {
  usePageTitle('Доступ')
  const me = useMe()
  const admin = can(me.data, 'keys:admin')
  const keys = useKeys(admin)
  const audit = useKeyAudit(admin)
  const create = useCreateKey()
  const update = useUpdateKey()
  const rotate = useRotateKey()
  const revoke = useRevokeKey()

  const nameId = useId()
  const [name, setName] = useState('')
  const [scopes, setScopes] = useState<readonly Scope[]>(DEFAULT_SCOPES)
  const [expiry, setExpiry] = useState<ExpiryChoice>('never')
  const [secret, setSecret] = useState<{ name: string; value: string } | null>(null)
  const [copied, setCopied] = useState(false)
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
      <EmptyState title="Раздел недоступен">
        Ключи выдаёт тот, у кого есть право управлять доступом.
      </EmptyState>
    )
  }

  const rows = sortKeys(keys.data?.keys ?? [])
  // A failed read is not a failed write: the list has its own notice above, and printing
  // its error again under "Ключ не сохранён" says the reader lost something they never sent.
  const error = create.error ?? update.error ?? rotate.error ?? revoke.error
  const stale = staleLine(keys.data?.stale ?? 0)

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = name.trim()
    if (!trimmed || scopes.length === 0) return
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

  return (
    <div className="space-y-6">
      <PageHeader
        title="Доступ"
        description={
          /* A key is not asked for on this machine, so the screen would otherwise look like
             a feature that does nothing here. One line, and only in the mode that needs it. */
          me.data?.kind === 'local'
            ? 'Приложение открыто локально и ключа не спрашивает. Ключи понадобятся, когда его откроют по сети.'
            : undefined
        }
      />

      {stale ? <p className="text-small text-ink-soft">{stale}</p> : null}

      {keys.isPending ? (
        <Skeleton rows={3} />
      ) : keys.isError ? (
        <ErrorNotice
          error={keys.error}
          title="Список ключей не получен"
          onRetry={() => void keys.refetch()}
        />
      ) : rows.length === 0 ? (
        <p className="text-body text-ink-soft">Ключей пока нет.</p>
      ) : (
        <div>
          {/* Structure, not content: the column names are read once and then skipped. */}
          <div className="rule-label hidden grid-cols-[minmax(0,1fr)_minmax(0,2fr)_8.5rem_7rem_2rem] gap-3 border-b border-rule pb-1.5 md:grid">
            <span>Имя</span>
            <span>Права</span>
            <span className="whitespace-nowrap">Последний раз</span>
            <span>Состояние</span>
            <span className="sr-only">Действия</span>
          </div>
          <ul>
            {rows.map((key) => (
              <li
                key={key.id}
                className="grid grid-cols-[minmax(0,1fr)_2.75rem] items-start gap-x-3 border-b border-rule py-2.5 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_8.5rem_7rem_2rem] md:items-center"
              >
                <div className="min-w-0 md:col-start-1 md:row-start-1">
                  {renaming?.id === key.id ? (
                    <form
                      className="flex items-center gap-1"
                      onSubmit={(event) => {
                        event.preventDefault()
                        const value = renaming.value.trim()
                        if (!value) return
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
                        onChange={(event) => setRenaming({ id: key.id, value: event.target.value })}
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
                  ) : (
                    <>
                      <p className="truncate text-body text-ink">{key.name}</p>
                      {usageLine(key.usage) ? (
                        <p className="text-caption text-ink-faint">{usageLine(key.usage)}</p>
                      ) : null}
                    </>
                  )}
                </div>
                {/* Desktop reads the four facts as columns under their headings; the phone
                    reads the same facts as one caption. One markup, two geometries - each
                    cell named so the grid does not have to guess where it goes. */}
                <p className="hidden text-small text-ink-soft md:col-start-2 md:row-start-1 md:block">
                  {rightsLabel(key.scopes)}
                </p>
                <p className="hidden whitespace-nowrap text-small text-ink-soft md:col-start-3 md:row-start-1 md:block">
                  {lastUsedLabel(key.last_used_at)}
                </p>
                <p className="hidden whitespace-nowrap text-small text-ink-soft md:col-start-4 md:row-start-1 md:block">
                  {stateLabel(key)}
                </p>
                {/* The phone has no columns, so the same three facts read as two captions.
                    Split where the phrase splits: a wrap in the middle of "ни разу ·
                    бессрочно" reads as one run-on sentence, not as two facts. */}
                <p className="col-start-1 row-start-2 text-caption text-ink-faint md:hidden">
                  {rightsLabel(key.scopes)}
                </p>
                <p className="col-start-1 row-start-3 text-caption text-ink-faint md:hidden">
                  {lastUsedLabel(key.last_used_at)} · {stateLabel(key)}
                </p>
                <div className="col-start-2 row-start-1 justify-self-end md:col-start-5 md:row-start-1">
                  {key.status === 'revoked' ? null : (
                    <ActionsMenu
                      label={`Действия с ключом «${key.name}»`}
                      items={[
                        {
                          label: 'Переименовать',
                          onSelect: () => setRenaming({ id: key.id, value: key.name }),
                        },
                        {
                          label: 'Новый секрет',
                          onSelect: () => setConfirm({ kind: 'rotate', key }),
                        },
                        {
                          label: 'Отозвать',
                          danger: true,
                          onSelect: () => setConfirm({ kind: 'revoke', key }),
                        },
                      ]}
                    />
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {confirm ? (
        <section
          aria-label={confirm.kind === 'rotate' ? 'Смена секрета' : 'Отзыв ключа'}
          className="space-y-2 border border-rule-strong p-3"
        >
          {/* A second step that says what happens next instead of asking "вы уверены?". */}
          <p className="text-small text-ink-soft">
            {confirm.kind === 'rotate'
              ? `Новый секрет для «${confirm.key.name}». Прежний перестанет работать сразу, диалоги останутся.`
              : `«${confirm.key.name}» перестанет работать сразу. Диалоги и журнал останутся.`}
          </p>
          {/* 8px, not 4: two bordered buttons closer than that read as one control split in
              two, and the safe choice must not look like half of the dangerous one. */}
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" autoFocus onClick={() => setConfirm(null)}>
              Отмена
            </Button>
            <Button
              variant={confirm.kind === 'rotate' ? 'primary' : 'danger'}
              size="sm"
              disabled={rotate.isPending || revoke.isPending}
              onClick={() => {
                const { kind, key } = confirm
                if (kind === 'rotate') {
                  rotate.mutate(key.id, {
                    onSuccess: (result) => {
                      setConfirm(null)
                      setSecret({ name: result.key.name, value: result.secret })
                    },
                  })
                } else {
                  revoke.mutate(key.id, { onSuccess: () => setConfirm(null) })
                }
              }}
            >
              {confirm.kind === 'rotate' ? 'Сменить секрет' : 'Отозвать'}
            </Button>
          </div>
        </section>
      ) : null}

      {error ? <ErrorNotice error={error} title="Ключ не сохранён" /> : null}

      {secret ? (
        <section className="max-w-[45rem] space-y-3">
          <div className="space-y-1.5">
            <h2 className="font-serif text-title-sm text-ink">Секрет ключа «{secret.name}»</h2>
            <p className="text-small text-ink-soft">
              Показывается один раз. Передайте тому, кому выдан ключ.
            </p>
          </div>
          {/* `break-all`: a 47-character secret must wrap inside the sheet, not push the
              page sideways on a phone. */}
          <code className="block w-full break-all border border-rule bg-sheet px-2.5 py-2 font-mono text-small text-ink">
            {secret.value}
          </code>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                void copyText(secret.value).then((ok) => setCopied(ok))
              }}
            >
              {copied ? 'Скопировано' : 'Скопировать'}
            </Button>
            <Button
              size="sm"
              onClick={() => {
                setSecret(null)
                setCopied(false)
              }}
            >
              Готово
            </Button>
            <span aria-live="polite" className="sr-only">
              {copied ? 'Секрет скопирован' : ''}
            </span>
          </div>
        </section>
      ) : (
        <section className="max-w-[45rem] space-y-4 pt-1">
          <h2 className="font-serif text-title-sm text-ink">Новый ключ</h2>
          <form className="space-y-4" onSubmit={submit}>
            <div className="space-y-1.5">
              <label htmlFor={nameId} className="rule-label block">
                Имя
              </label>
              <input
                id={nameId}
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Анна П."
                autoComplete="off"
                className="field max-w-sm"
              />
            </div>

            <fieldset className="space-y-2">
              <legend className="rule-label pb-1.5">Права</legend>
              <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
                {SCOPE_CHOICES.map((choice) => (
                  <label key={choice.value} className="flex items-start gap-2">
                    <span className="relative mt-0.5 flex size-4 shrink-0 items-center justify-center">
                      <input
                        type="checkbox"
                        checked={scopes.includes(choice.value)}
                        onChange={(event) => toggleScope(choice.value, event.target.checked)}
                        className="peer size-4 appearance-none rounded-control border border-rule-strong bg-sheet transition-colors checked:border-ink checked:bg-ink"
                      />
                      <svg
                        viewBox="0 0 12 12"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                        className="pointer-events-none absolute size-3 text-sheet opacity-0 transition-opacity peer-checked:opacity-100"
                      >
                        <path d="M2 6.2 4.7 9 10 3.4" />
                      </svg>
                    </span>
                    <span className="min-w-0">
                      <span className="block text-small text-ink">{choice.label}</span>
                      <span className="block text-caption text-ink-faint">{choice.detail}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>

            <fieldset className="space-y-1.5">
              <legend className="rule-label pb-1.5">Срок</legend>
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                {(
                  [
                    ['never', 'Бессрочно'],
                    ['90d', `${EXPIRY_HORIZON_DAYS} дней`],
                  ] as const
                ).map(([value, label]) => (
                  <label key={value} className="flex items-center gap-2 text-small text-ink-soft">
                    <input
                      type="radio"
                      name="expiry"
                      checked={expiry === value}
                      onChange={() => setExpiry(value)}
                      className="size-4 appearance-none rounded-full border border-rule-strong bg-sheet transition-colors checked:border-[5px] checked:border-ink"
                    />
                    {label}
                  </label>
                ))}
              </div>
            </fieldset>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="submit"
                disabled={!name.trim() || scopes.length === 0 || create.isPending}
              >
                Создать ключ
              </Button>
              {/* A disabled button that does not say why reads as a bug. */}
              {scopes.length === 0 ? (
                <span className="text-caption text-ink-faint">Отметьте хотя бы одно право.</span>
              ) : null}
            </div>
          </form>
        </section>
      )}

      {audit.data && audit.data.events.length > 0 ? (
        <section className="max-w-[45rem] space-y-2 pt-1">
          <h2 className="rule-label">Журнал</h2>
          <ul className="space-y-1">
            {audit.data.events.slice(0, 8).map((event) => (
              <li
                key={`${event.at}-${event.action}-${event.key_id}`}
                className="font-mono text-caption text-ink-faint"
              >
                {auditLine(event, rows)}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}
