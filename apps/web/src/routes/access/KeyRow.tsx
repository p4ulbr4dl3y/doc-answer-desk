import { useId } from 'react'

import type { KeyView } from '@/api/types'
import { ActionsMenu } from '@/components/ActionsMenu'
import { ConfirmInline } from '@/components/ConfirmInline'
import { NameEditActions } from '@/components/NameEditActions'
import { ErrorNotice } from '@/components/ui'
import { createdLabel, lastUsedLabel, rightsLabel, stateLabel, usageLine } from '@/lib/access'
import { describeError } from '@/lib/errors'

import { COLUMNS } from './columns'

type Confirm = { kind: 'rotate' | 'revoke'; key: KeyView } | null
type Renaming = { id: string; value: string } | null

type RowActions = {
  update: {
    mutate: (
      body: { keyId: string; body: { name: string } },
      options: { onSuccess: () => void },
    ) => void
    isPending: boolean
    isError: boolean
    error: unknown
  }
  rotate: {
    mutate: (
      id: string,
      options: { onSuccess: (result: { key: KeyView; secret: string }) => void },
    ) => void
    isPending: boolean
    error: unknown
  }
  revoke: {
    mutate: (id: string, options: { onSuccess: () => void }) => void
    isPending: boolean
    error: unknown
  }
}

/**
 * One key, read across five columns on a desk and as a stack of captions on a phone.
 *
 * The row owns the two questions asked from it — a new name and a new secret — because a
 * confirmation belongs under the row it is about: a band under a long table answers a click
 * the reader made somewhere above the fold, and reads as nothing having happened.
 */
export function KeyRow({
  row,
  renaming,
  onRename,
  confirm,
  onConfirm,
  onSecret,
  resetErrors,
  update,
  rotate,
  revoke,
}: {
  row: KeyView
  renaming: Renaming
  onRename: (next: Renaming) => void
  confirm: Confirm
  onConfirm: (next: Confirm) => void
  onSecret: (next: { name: string; value: string }) => void
  resetErrors: () => void
  update: RowActions['update']
  rotate: RowActions['rotate']
  revoke: RowActions['revoke']
}) {
  const dead = row.status === 'revoked'
  const usage = usageLine(row.usage)
  const key = row
  const setRenaming = onRename
  const setConfirm = onConfirm
  const setSecret = onSecret
  const failed = update.isError && renaming?.id === key.id
  const failureId = useId()

  return (
    <li className="border-b border-rule">
      <div
        className={`grid grid-cols-[minmax(0,1fr)_2.75rem] items-start gap-x-3 py-2.5 md:items-center ${COLUMNS}`}
      >
        <div className="min-w-0 md:col-start-1 md:row-start-1">
          {renaming?.id === key.id ? (
            <>
              <form
                className="flex flex-wrap items-center gap-1"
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
                  // The field is still open after a refusal, so it can say that it is the
                  // one that was refused — and point at the sentence that says why.
                  aria-invalid={failed ? true : undefined}
                  aria-describedby={failed ? failureId : undefined}
                  onChange={(event) => setRenaming({ id: key.id, value: event.target.value })}
                  onKeyDown={(event) => {
                    if (event.key === 'Escape') setRenaming(null)
                  }}
                  className="field min-h-11 min-w-0 flex-1 basis-32 md:min-h-8"
                />
                <NameEditActions busy={update.isPending} onCancel={() => setRenaming(null)} />
              </form>
              {update.isError ? (
                <p id={failureId} role="alert" className="mt-1 text-caption text-rust">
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
                className={`truncate font-medium text-body ${dead ? 'text-ink-faint' : 'text-ink'}`}
              >
                {key.name}
              </p>
              {usage ? (
                <p className="hidden text-caption text-ink-faint md:block">{usage}</p>
              ) : null}
            </>
          )}
          {/* The phone has no columns, so the same facts sit under the name as
                      captions - inside the cell, not across grid rows, or the 40px
                      menu button would set the height of the name's row and leave a
                      hole under it. */}
          <p className="text-caption text-ink-faint md:hidden">{rightsLabel(key.scopes)}</p>
          {/* The four facts the row calls its own: issued, last worked,
                      still works. The phone has no columns, so the same four stand
                      here - the issue date included, or the phone would read three. */}
          <p className="numeric font-mono text-caption text-ink-faint md:hidden">
            {createdLabel(key)} · {lastUsedLabel(key.last_used_at)} · {stateLabel(key)}
            {usage ? ` · ${usage}` : ''}
          </p>
        </div>
        {/* Desktop reads the four facts as columns under their headings; the
                    phone reads the same facts as two captions. One markup, two
                    geometries - each cell named so the grid does not have to guess
                    where it goes. */}
        <p className="hidden min-w-0 break-words text-small text-ink-soft md:col-start-2 md:row-start-1 md:block">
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
                actionLabel={confirm.kind === 'rotate' ? 'Сменить секрет' : 'Отозвать'}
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
                      },
                    })
                  } else {
                    revoke.mutate(target.id, { onSuccess: () => setConfirm(null) })
                  }
                }}
              />
            </div>
          </div>
          {/* The open confirmation owns the failure of its own act: an older
                        error from another mutation is already cleared by `resetErrors`. */}
          {confirm.kind === 'rotate' && rotate.error ? (
            <ErrorNotice error={rotate.error} title="Ключ не сохранён" />
          ) : null}
          {confirm.kind === 'revoke' && revoke.error ? (
            <ErrorNotice error={revoke.error} title="Ключ не сохранён" />
          ) : null}
        </section>
      ) : null}
    </li>
  )
}
