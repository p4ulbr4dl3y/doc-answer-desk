import { useCallback, useEffect, useRef, useState } from 'react'

import { useUpload } from '@/api/queries'
import { formatBytes } from '@/lib/format'
import type { UploadDraft as Draft } from '@/lib/upload'
import { addUploads, MAX_UPLOAD_BYTES } from '@/lib/upload'

/**
 * The files a reader wants to add, before any of them is sent.
 *
 * The state lives here rather than in a card, because the page has three ways in — the
 * button, a drop anywhere on the screen, and a paste — and all three must land in the same
 * queue. Titles are per file because a scanned stack arrives unnamed; the queue is
 * sequential because the server's OCR runs one document at a time.
 */
export function useUploads({ onAccepted }: { onAccepted: (jobId: string) => void }) {
  const upload = useUpload()
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [rejected, setRejected] = useState<string | null>(null)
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
        ? `Не подошли: ${refused.join(', ')}. Нужен PDF, PNG или JPEG до ${formatBytes(MAX_UPLOAD_BYTES)}.`
        : null,
    )
  }, [])

  // A screenshot arrives with Ctrl/Cmd+V, so the page listens while this screen is on.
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

  function retitle(id: string, title: string) {
    setDrafts((current) => current.map((draft) => (draft.id === id ? { ...draft, title } : draft)))
  }

  function remove(id: string) {
    setDrafts((current) => current.filter((draft) => draft.id !== id))
  }

  async function submit() {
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
    if (firstJob) onAccepted(firstJob)
  }

  return {
    drafts,
    add,
    retitle,
    remove,
    clear: () => {
      setDrafts([])
      setRejected(null)
    },
    submit,
    busy,
    sent,
    sendingId,
    rejected,
    error: upload.error,
    isError: upload.isError,
  }
}

export type Uploads = ReturnType<typeof useUploads>

/**
 * The page is the drop target.
 *
 * A frame in the middle of the screen asked the reader to aim at a rectangle; a folder
 * dragged from a file manager lands anywhere. The overlay appears only while a file is
 * actually over the page, so nothing is reserved for a gesture that happens once a day.
 */
export function usePageDrop(onFiles: (files: FileList) => void) {
  const [dragging, setDragging] = useState(false)
  const depth = useRef(0)
  const accept = useRef(onFiles)
  useEffect(() => {
    accept.current = onFiles
  }, [onFiles])

  useEffect(() => {
    function carriesFiles(event: DragEvent): boolean {
      return Array.from(event.dataTransfer?.types ?? []).includes('Files')
    }
    function onEnter(event: DragEvent) {
      if (!carriesFiles(event)) return
      depth.current += 1
      setDragging(true)
    }
    function onLeave(event: DragEvent) {
      if (!carriesFiles(event)) return
      depth.current = Math.max(0, depth.current - 1)
      if (depth.current === 0) setDragging(false)
    }
    function onOver(event: DragEvent) {
      // Without this the browser refuses the drop and opens the file instead, which
      // navigates away from the queue and loses every draft in it.
      if (carriesFiles(event)) event.preventDefault()
    }
    function onDrop(event: DragEvent) {
      if (!carriesFiles(event)) return
      event.preventDefault()
      depth.current = 0
      setDragging(false)
      if (event.dataTransfer?.files.length) accept.current(event.dataTransfer.files)
    }
    window.addEventListener('dragenter', onEnter)
    window.addEventListener('dragleave', onLeave)
    window.addEventListener('dragover', onOver)
    window.addEventListener('drop', onDrop)
    return () => {
      window.removeEventListener('dragenter', onEnter)
      window.removeEventListener('dragleave', onLeave)
      window.removeEventListener('dragover', onOver)
      window.removeEventListener('drop', onDrop)
    }
  }, [])

  return dragging
}
