import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, DragEvent, FormEvent } from 'react'

import { useUpload } from '@/api/queries'
import { fileName, formatBytes } from '@/lib/format'
import type { UploadDraft as Draft } from '@/lib/upload'
import { addUploads } from '@/lib/upload'

import { Button, Card, ErrorNotice } from './ui'

const ACCEPTED = '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg'

/**
 * The files a reader wants to add, before any of them is sent. Titles are per file because
 * a scanned stack arrives unnamed; the queue is sequential because the server's OCR runs
 * one document at a time, so sending in parallel only risks the upload limit.
 */
export function UploadCard({ onAccepted }: { onAccepted: (jobId: string) => void }) {
  const upload = useUpload()
  const form = useRef<HTMLFormElement | null>(null)
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [rejected, setRejected] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // Stable, so the paste listener is registered once; the queue itself is updated through
  // a functional setter, which always sees the current drafts rather than a stale render.
  const add = useCallback((files: FileList | readonly File[] | null) => {
    const incoming = Array.from(files ?? [])
    if (incoming.length === 0) return
    const { rejected: refused } = addUploads([], incoming)
    setDrafts((current) => addUploads(current, incoming).drafts)
    setRejected(
      refused.length > 0
        ? `Не подошли: ${refused.join(', ')}. Нужен PDF, PNG или JPEG до 64 МБ.`
        : null,
    )
  }, [])

  // A screenshot arrives with Ctrl/Cmd+V, so the page listens while this card is on screen.
  useEffect(() => {
    function onPaste(event: ClipboardEvent) {
      const files = event.clipboardData?.files
      if (files && files.length > 0) {
        event.preventDefault()
        add(files)
      }
    }
    document.addEventListener('paste', onPaste)
    return () => document.removeEventListener('paste', onPaste)
  }, [add])

  function change(event: ChangeEvent<HTMLInputElement>) {
    add(event.target.files)
    event.target.value = ''
  }

  function drop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault()
    add(event.dataTransfer.files)
  }

  function retitle(id: string, title: string) {
    setDrafts((current) => current.map((draft) => (draft.id === id ? { ...draft, title } : draft)))
  }

  function remove(id: string) {
    setDrafts((current) => current.filter((draft) => draft.id !== id))
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (drafts.length === 0 || busy) return
    setBusy(true)
    let firstJob: string | null = null
    for (const draft of drafts) {
      try {
        const accepted = await upload.mutateAsync({ file: draft.file, title: draft.title })
        firstJob ??= accepted.job_id
        setDrafts((current) => current.filter((item) => item.id !== draft.id))
      } catch {
        setDrafts((current) =>
          current.map((item) =>
            item.id === draft.id
              ? { ...item, error: 'Файл не загрузился. Попробуйте ещё раз.' }
              : item,
          ),
        )
      }
    }
    setBusy(false)
    form.current?.reset()
    if (firstJob) onAccepted(firstJob)
  }

  return (
    <Card title="Загрузить документы">
      <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-3 px-4 py-3">
        <label
          onDragOver={(event) => event.preventDefault()}
          onDrop={drop}
          className="flex min-h-20 cursor-pointer flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-neutral-300 bg-white px-3 text-sm transition-colors hover:bg-neutral-50 focus-within:border-neutral-900"
        >
          <input type="file" multiple accept={ACCEPTED} onChange={change} className="sr-only" />
          <span className="rounded-md bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white">
            Выбрать файлы
          </span>
          <span className="text-center text-xs text-neutral-500">
            Перетащите сюда или вставьте скриншот: PDF, PNG или JPEG, до 64 МБ каждый.
          </span>
        </label>

        {rejected ? (
          <p role="status" className="text-xs text-amber-800">
            {rejected}
          </p>
        ) : null}

        {drafts.length > 0 ? (
          <ul
            aria-label="Файлы к загрузке"
            className="divide-y divide-neutral-100 rounded-md border border-neutral-200"
          >
            {drafts.map((draft) => (
              <li key={draft.id} className="space-y-1 px-3 py-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="min-w-0 truncate text-sm font-medium" title={draft.file.name}>
                    {fileName(draft.file.name)}
                  </span>
                  <span className="shrink-0 text-xs text-neutral-500">
                    {formatBytes(draft.file.size)}
                  </span>
                  <button
                    type="button"
                    onClick={() => remove(draft.id)}
                    aria-label={`Убрать ${draft.file.name}`}
                    className="rounded px-1 text-neutral-500 hover:bg-neutral-100 hover:text-neutral-900"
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
                    onChange={(event) => retitle(draft.id, event.target.value)}
                    placeholder="Название (необязательно)"
                    className="min-h-9 w-full rounded-md border border-neutral-300 bg-white px-2 text-sm outline-none focus:border-neutral-900"
                  />
                </label>
                {draft.error ? (
                  <p role="alert" className="text-xs text-red-700">
                    {draft.error}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}

        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={drafts.length === 0 || busy}>
            {busy
              ? 'Загружаю…'
              : `Загрузить ${drafts.length > 0 ? `(${drafts.length})` : ''}`.trim()}
          </Button>
          {drafts.length > 0 ? (
            <span className="text-xs text-neutral-500">{drafts.length} в очереди</span>
          ) : null}
        </div>

        {upload.isError ? <ErrorNotice error={upload.error} title="Файл не загрузился" /> : null}
      </form>
    </Card>
  )
}
