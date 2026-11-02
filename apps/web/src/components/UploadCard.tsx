import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, DragEvent, FormEvent } from 'react'

import { useUpload } from '@/api/queries'
import { fileName, formatBytes, plural } from '@/lib/format'
import type { UploadDraft as Draft } from '@/lib/upload'
import { addUploads } from '@/lib/upload'

import { Button, ErrorNotice } from './ui'

const ACCEPTED = '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg'

/**
 * The files a reader wants to add, before any of them is sent. Titles are per file because
 * a scanned stack arrives unnamed; the queue is sequential because the server's OCR runs
 * one document at a time, so sending in parallel only risks the upload limit.
 *
 * One affordance, not two. The whole frame is the picker — drag onto it, paste into the
 * page, or activate the file field it holds; a second bordered "choose files" caption on
 * top of a clickable frame only asked the reader which of the two identical things to
 * press. The send button appears with the first file: an empty screen has nothing to send,
 * and a disabled primary there is furniture that has to be explained away.
 */
export function UploadCard({ onAccepted }: { onAccepted: (jobId: string) => void }) {
  const upload = useUpload()
  const form = useRef<HTMLFormElement | null>(null)
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [rejected, setRejected] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const [busy, setBusy] = useState(false)
  // A batch is sent one file at a time; the count is the only honest progress there is.
  const [sent, setSent] = useState<{ done: number; total: number } | null>(null)
  const [sendingId, setSendingId] = useState<string | null>(null)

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
    setDragging(false)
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
      setSendingId(draft.id)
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
      setSendingId(null)
      setSent({ done: index + 1, total: drafts.length })
    }
    setSent(null)
    setBusy(false)
    form.current?.reset()
    if (firstJob) onAccepted(firstJob)
  }

  const bytes = drafts.reduce((sum, draft) => sum + draft.file.size, 0)
  const countLabel = `${drafts.length} ${plural(drafts.length, 'файл', 'файла', 'файлов')}`

  return (
    <form ref={form} onSubmit={(event) => void submit(event)} className="space-y-3">
      {/*
          The frame is tall because it is the screen's whole job: on a first run it is the
          only thing to do, and a 176px slot floating in a full page reads as a leftover.
        */}
      <label
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={drop}
        className={`group flex cursor-pointer flex-wrap items-center justify-center rounded-panel border border-dashed px-4 text-center transition-colors duration-150 ease-out-quick ${
          drafts.length > 0
            ? 'min-h-20 gap-x-3 gap-y-1 py-3'
            : 'min-h-[clamp(9rem,20vh,12rem)] flex-col gap-2 py-8'
        } ${
          dragging
            ? 'border-ink bg-paper'
            : 'border-rule-strong bg-paper/60 hover:border-ink-faint focus-within:border-ink'
        }`}
      >
        {drafts.length === 0 ? (
          <>
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
              aria-hidden="true"
              className={`size-7 transition-colors ${dragging ? 'text-ink' : 'text-ink-faint'}`}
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
          </>
        ) : (
          // With files queued the frame is no longer the screen's job: it becomes the
          // quiet way to add one more, a row instead of a stage.
          <span className="text-caption text-ink-soft">
            Перетащите ещё файлы или вставьте скриншот
          </span>
        )}
        {/*
            The field itself is hidden and the label is the control, because a native file
            input prints its own button in the browser's language — "Choose Files" in the
            middle of a Russian sentence. The frame is the button: it carries the hover and
            the focus ring, so a second shape that looks pressable inside it would only ask
            the same question twice.
          */}
        <input
          type="file"
          multiple
          accept={ACCEPTED}
          onChange={change}
          aria-label="Файлы для загрузки"
          className="peer sr-only"
        />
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
              <div className="flex items-center gap-2">
                <span
                  className="min-w-0 flex-1 truncate text-small font-medium"
                  title={draft.file.name}
                >
                  {fileName(draft.file.name)}
                </span>
                {sendingId === draft.id ? (
                  <span className="shrink-0 font-mono text-caption text-ink-faint">отправляю…</span>
                ) : (
                  <span className="numeric shrink-0 font-mono text-caption text-ink-faint">
                    {formatBytes(draft.file.size)}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => remove(draft.id)}
                  disabled={busy}
                  aria-label={`Убрать ${draft.file.name}`}
                  className="-mr-2 flex size-11 shrink-0 items-center justify-center rounded-control text-base leading-none text-ink-faint transition-colors hover:bg-rule/60 hover:text-ink disabled:opacity-40 md:size-8"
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
                  disabled={busy}
                  onChange={(event) => retitle(draft.id, event.target.value)}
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
      ) : null}

      {drafts.length > 0 ? (
        <div className="flex flex-wrap items-center gap-3 border-t border-rule pt-3">
          {/* On a phone the send button is the row: the count and the way out follow it. */}
          <Button type="submit" disabled={busy} className="max-md:w-full">
            {sent
              ? sent.total > 1
                ? `Загружаю ${sent.done} из ${sent.total}`
                : 'Загружаю…'
              : `Загрузить ${countLabel}`}
          </Button>
          <span className="numeric font-mono text-caption text-ink-faint">
            всего {formatBytes(bytes)}
          </span>
          <Button
            variant="ghost"
            size="sm"
            type="button"
            disabled={busy}
            onClick={() => {
              setDrafts([])
              setRejected(null)
            }}
          >
            Очистить
          </Button>
          <p role="status" className="sr-only">
            {sent ? `Загружено ${sent.done} из ${sent.total}` : ''}
          </p>
        </div>
      ) : null}

      {upload.isError ? <ErrorNotice error={upload.error} title="Файл не загрузился" /> : null}
    </form>
  )
}
