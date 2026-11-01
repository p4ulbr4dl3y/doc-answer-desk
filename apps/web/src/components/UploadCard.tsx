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
  // A batch is sent one file at a time; the count is the only honest progress there is.
  const [sent, setSent] = useState<{ done: number; total: number } | null>(null)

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
    setSent({ done: 0, total: drafts.length })
    let firstJob: string | null = null
    for (const [index, draft] of drafts.entries()) {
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
      setSent({ done: index + 1, total: drafts.length })
    }
    setSent(null)
    setBusy(false)
    form.current?.reset()
    if (firstJob) onAccepted(firstJob)
  }

  return (
    <Card title="Загрузить файлы">
      <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-3 px-4 py-4">
        <label
          onDragOver={(event) => event.preventDefault()}
          onDrop={drop}
          className="group flex min-h-44 cursor-pointer flex-col items-center justify-center gap-2 rounded-panel border border-dashed border-rule-strong bg-paper/60 px-4 py-6 text-center transition-colors duration-150 ease-out-quick hover:border-ink-faint hover:bg-sheet focus-within:border-ink"
        >
          <input type="file" multiple accept={ACCEPTED} onChange={change} className="sr-only" />
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            aria-hidden="true"
            className="size-7 text-ink-faint transition-colors group-hover:text-ink-soft"
          >
            <path d="M6 3.5h7l4 4v13H6z" strokeLinejoin="round" />
            <path d="M13 3.5V8h4" strokeLinejoin="round" />
            <path d="M12 17v-5m0 0-2 2m2-2 2 2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="text-small font-medium text-ink">
            <span className="md:hidden">Выберите файлы или вставьте скриншот</span>
            <span className="hidden md:inline">Перетащите файлы или вставьте скриншот</span>
          </span>
          <span className="text-caption leading-5 text-ink-faint">
            PDF, PNG или JPEG · до 64 МБ каждый
          </span>
          <span className="mt-1 rounded-control border border-rule-strong bg-sheet px-3 py-1.5 text-caption font-medium text-ink">
            Выбрать на устройстве
          </span>
        </label>

        {rejected ? (
          <p role="status" className="text-caption text-rust">
            {rejected}
          </p>
        ) : null}

        {drafts.length > 0 ? (
          <ul
            aria-label="Файлы к загрузке"
            className="divide-y divide-rule rounded-control border border-rule"
          >
            {drafts.map((draft) => (
              <li key={draft.id} className="space-y-1 px-3 py-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="min-w-0 truncate text-small font-medium" title={draft.file.name}>
                    {fileName(draft.file.name)}
                  </span>
                  <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
                    {formatBytes(draft.file.size)}
                  </span>
                  <button
                    type="button"
                    onClick={() => remove(draft.id)}
                    aria-label={`Убрать ${draft.file.name}`}
                    className="-mr-2 flex size-11 shrink-0 items-center justify-center rounded-control text-base leading-none text-ink-faint transition-colors hover:bg-rule/60 hover:text-ink md:size-8"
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
                    className="field"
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
        ) : null}

        <div className="flex flex-wrap items-center gap-3 border-t border-rule pt-1">
          <Button type="submit" disabled={drafts.length === 0 || busy}>
            {sent
              ? sent.total > 1
                ? `Загружаю ${sent.done} из ${sent.total}`
                : 'Загружаю…'
              : `Загрузить ${drafts.length > 0 ? `(${drafts.length})` : ''}`.trim()}
          </Button>
        </div>

        {upload.isError ? <ErrorNotice error={upload.error} title="Файл не загрузился" /> : null}
      </form>
    </Card>
  )
}
