import type { ReactNode } from 'react'

import { fileName, formatBytes, plural } from '@/lib/format'
import type { Uploads } from '@/hooks/uploads'

import { buttonClass } from './button'
import { Button, ErrorNotice } from './ui'

const ACCEPTED = '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg'

/**
 * The way in, as a button rather than as a stage.
 *
 * A 176px dashed frame was the largest object on a screen whose real subject is the queue:
 * it stood for one action and said nothing. The frame is still here — as the whole page,
 * while a file is over it (see `usePageDrop`) — so the affordance is bigger than it was
 * and costs no room when nobody is dragging.
 */
export function UploadButton({
  uploads,
  variant = 'secondary',
  className = '',
  children,
}: {
  uploads: Uploads
  variant?: 'primary' | 'secondary'
  className?: string
  children?: ReactNode
}) {
  return (
    <label className={buttonClass({ variant, className })}>
      {children ?? 'Добавить файлы'}
      {/* No `aria-label`: the label's own words are what the field is called, so the name
          a screen reader announces is the name the reader reads. */}
      <input
        type="file"
        multiple
        accept={ACCEPTED}
        onChange={(event) => {
          uploads.add(event.target.files)
          event.target.value = ''
        }}
        className="sr-only"
      />
    </label>
  )
}

/**
 * The files chosen and not yet sent: one row each, a name, a size, and the title the
 * corpus will show. It sits under the page's header, where the reader just pressed the
 * button, and disappears when the last file is sent.
 */
export function DraftList({ uploads }: { uploads: Uploads }) {
  const { drafts } = uploads
  if (drafts.length === 0) return null
  const bytes = drafts.reduce((sum, draft) => sum + draft.file.size, 0)
  const countLabel = `${drafts.length} ${plural(drafts.length, 'файл', 'файла', 'файлов')}`

  return (
    <section aria-label="Файлы к загрузке" className="rounded-panel border border-rule bg-sheet">
      <ul className="divide-y divide-rule">
        {drafts.map((draft) => (
          <li key={draft.id} className="space-y-1 px-4 py-2.5">
            <div className="flex items-center gap-2">
              <span
                className="min-w-0 flex-1 truncate font-mono text-small text-ink"
                title={draft.file.name}
              >
                {fileName(draft.file.name)}
              </span>
              {uploads.sendingId === draft.id ? (
                <span className="shrink-0 font-mono text-caption text-ink-faint">отправляю…</span>
              ) : (
                <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
                  {formatBytes(draft.file.size)}
                </span>
              )}
              <button
                type="button"
                onClick={() => uploads.remove(draft.id)}
                disabled={uploads.busy}
                aria-label={`Убрать ${draft.file.name}`}
                className="-mr-2 flex size-11 shrink-0 items-center justify-center rounded-control text-read leading-none text-ink-faint transition-colors can-hover:hover:bg-rule/60 can-hover:hover:text-ink disabled:opacity-40 md:size-8"
              >
                ×
              </button>
            </div>
            <label className="block">
              <span className="sr-only">Название для {draft.file.name}</span>
              <input
                type="text"
                value={draft.title}
                maxLength={300}
                disabled={uploads.busy}
                onChange={(event) => uploads.retitle(draft.id, event.target.value)}
                placeholder="Название (необязательно)"
                className="field max-w-md"
              />
            </label>
            {draft.error ? (
              <p role="alert" className="text-caption text-rust">
                {draft.error}
              </p>
            ) : null}
          </li>
        ))}
      </ul>

      <footer className="flex flex-wrap items-center gap-3 border-t border-rule px-4 py-3">
        {/* On a phone the send button is the row: the count and the way out follow it. */}
        <Button
          onClick={() => void uploads.submit()}
          disabled={uploads.busy}
          className="max-md:w-full"
        >
          {uploads.sent
            ? uploads.sent.total > 1
              ? `Загружаю ${uploads.sent.done} из ${uploads.sent.total}`
              : 'Загружаю…'
            : `Загрузить ${countLabel}`}
        </Button>
        {/* With one file the row already prints its size, and a total of one is the same
            number in the same unit twice. */}
        {drafts.length > 1 ? (
          <span className="numeric font-mono text-caption text-ink-faint">
            всего {formatBytes(bytes)}
          </span>
        ) : null}
        <Button variant="ghost" size="sm" disabled={uploads.busy} onClick={uploads.clear}>
          Очистить
        </Button>
        <p role="status" className="sr-only">
          {uploads.sent ? `Загружено ${uploads.sent.done} из ${uploads.sent.total}` : ''}
        </p>
      </footer>

      {uploads.isError ? (
        <div className="px-4 pb-3">
          <ErrorNotice error={uploads.error} title="Файл не загрузился" />
        </div>
      ) : null}
    </section>
  )
}
