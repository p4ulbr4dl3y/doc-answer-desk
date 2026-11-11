import type { ReactNode } from 'react'

import { BOUNDS, UPLOAD_MEDIA_TYPES } from '@/lib/wire'
import { fileName, formatBytes, plural } from '@/lib/format'
import type { Uploads } from '@/hooks/uploads'
import { sourceAddresses } from '@/lib/sources'
import { draftName, fileDrafts, sourceDrafts } from '@/lib/upload'

import { buttonClass } from './button'
import { Button, Card, CloseButton, ErrorNotice } from './ui'

// The file picker's filter is the same set the API accepts (`UPLOAD_MEDIA_TYPES`, generated
// into `lib/wire.ts`): an extension the server cannot sniff would be queued and then
// refused after the upload, and a format added on the server would stay unofferable here.
const EXTENSIONS: Record<(typeof UPLOAD_MEDIA_TYPES)[number], string> = {
  'application/pdf': '.pdf',
  'image/png': '.png',
  'image/jpeg': '.jpg,.jpeg',
  'image/webp': '.webp',
  'image/tiff': '.tif,.tiff',
  'image/bmp': '.bmp',
  'image/gif': '.gif',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
  'text/csv': '.csv',
  'text/markdown': '.md,.markdown',
  'text/html': '.html,.htm',
  'text/plain': '.txt',
}
const ACCEPTED = UPLOAD_MEDIA_TYPES.flatMap((type) => [type, EXTENSIONS[type]]).join(',')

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
 * The files chosen and not yet sent: one row each, a name, where it comes from, and the
 * title the corpus will show. It sits under the page's header, where the reader just
 * pressed the button, and disappears when the last file is sent.
 *
 * A file from the folder is a row like any other (ADR-0090). It has no size to print —
 * the connector holds the bytes — so the same place says where it is from, and two of
 * them with one name print their addresses, as they do in the folder's own list.
 */
export function DraftList({ uploads }: { uploads: Uploads }) {
  const { drafts } = uploads
  if (drafts.length === 0) return null
  const files = fileDrafts(drafts)
  const bytes = files.reduce((sum, draft) => sum + draft.file.size, 0)
  const addressOf = sourceAddresses(sourceDrafts(drafts))
  const countLabel = `${drafts.length} ${plural(drafts.length, 'файл', 'файла', 'файлов')}`

  return (
    <Card label="Файлы к загрузке">
      <ul className="divide-y divide-rule">
        {drafts.map((draft) => {
          const name = draftName(draft)
          const address = draft.kind === 'source' ? addressOf.get(draft.uri) : undefined
          // Two folder rows with one name are told apart aloud the way they are in ink.
          const spoken = address ? `${name}, ${address}` : name
          return (
            <li key={draft.id} className="space-y-1 px-4 py-2.5">
              <div className="flex items-center gap-2">
                <span
                  className="min-w-0 flex-1 truncate font-mono text-small text-ink"
                  title={draft.kind === 'file' ? draft.file.name : draft.uri}
                >
                  {draft.kind === 'file' ? fileName(name) : name}
                </span>
                {uploads.busy ? (
                  <span className="shrink-0 font-mono text-caption text-ink-faint">отправляю…</span>
                ) : draft.kind === 'file' ? (
                  <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
                    {formatBytes(draft.file.size)}
                  </span>
                ) : (
                  <span className="shrink-0 font-mono text-caption text-ink-faint">из папки</span>
                )}
                <CloseButton
                  label={`Убрать ${spoken}`}
                  title={uploads.busy ? 'Идёт отправка файлов' : undefined}
                  disabled={uploads.busy}
                  onClick={() => uploads.remove(draft.id)}
                  className="-mr-2"
                />
              </div>
              {address ? (
                <p className="numeric break-all font-mono text-caption text-ink-faint">{address}</p>
              ) : null}
              <label className="block">
                <span className="sr-only">Название для {spoken}</span>
                <input
                  type="text"
                  value={draft.title}
                  maxLength={BOUNDS.maxTitleLength}
                  disabled={uploads.busy}
                  title={uploads.busy ? 'Идёт отправка файлов' : undefined}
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
          )
        })}
      </ul>

      <footer className="flex flex-wrap items-center gap-3 border-t border-rule px-4 py-3">
        {/* On a phone the send button is the row: the count and the way out follow it. */}
        <Button
          onClick={() => void uploads.submit()}
          disabled={uploads.busy}
          className="max-md:w-full"
        >
          {uploads.busy ? 'Загружаю…' : `Загрузить ${countLabel}`}
        </Button>
        {/* With one file the row already prints its size, and a total of one is the same
            number in the same unit twice. Folder rows have no size here, so they add none. */}
        {files.length > 1 ? (
          <span className="numeric font-mono text-caption text-ink-faint">
            всего {formatBytes(bytes)}
          </span>
        ) : null}
        <Button variant="ghost" size="sm" disabled={uploads.busy} onClick={uploads.clear}>
          Очистить
        </Button>
      </footer>

      {uploads.failures.length > 0 ? (
        <div className="space-y-2 px-4 pb-3">
          {uploads.failures.map((failure) => (
            <ErrorNotice key={failure.title} error={failure.error} title={failure.title} />
          ))}
        </div>
      ) : null}
    </Card>
  )
}
