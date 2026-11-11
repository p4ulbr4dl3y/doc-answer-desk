import { useCallback, useEffect, useRef, useState } from 'react'

import { useIngest, useUpload } from '@/api/queries'
import { formatBytes } from '@/lib/format'
import { BOUNDS } from '@/lib/wire'
import type { UploadDraft as Draft } from '@/lib/upload'
import {
  addSources as withSources,
  addUploads,
  fileDrafts,
  MAX_UPLOAD_BYTES,
  sourceDrafts,
  sourceTitles,
} from '@/lib/upload'

/**
 * The files a reader wants to add, before any of them is sent.
 *
 * The state lives here rather than in a card, because the page has four ways in — the
 * button, a drop anywhere on the screen, a paste, and the folder's list — and all four must
 * land in the same queue. Titles are per file because a scanned stack arrives unnamed and a
 * folder names its files for a file system, not for a reader; the queue is sequential
 * because the server's OCR runs one document at a time.
 *
 * One button sends the list, and the transport stays what it is: bytes go as one upload,
 * addresses as one ingest request (ADR-0090). Each is its own job, and each half that is
 * refused keeps its rows — a rejected request admitted nothing.
 */
export function useUploads({ onAccepted }: { onAccepted: (jobId: string) => void }) {
  const upload = useUpload()
  const ingest = useIngest()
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

  const addSources = useCallback((rows: readonly { uri: string; label: string }[]) => {
    setDrafts((current) => withSources(current, rows))
  }, [])

  function retitle(id: string, title: string) {
    setDrafts((current) => current.map((draft) => (draft.id === id ? { ...draft, title } : draft)))
  }

  function remove(id: string) {
    setDrafts((current) => current.filter((draft) => draft.id !== id))
  }

  async function submit() {
    if (drafts.length === 0 || busy) return
    const files = fileDrafts(drafts)
    const sources = sourceDrafts(drafts)
    if (
      files.length > BOUNDS.maxFilterDocuments ||
      files.reduce((sum, draft) => sum + draft.file.size, 0) > MAX_UPLOAD_BYTES
    ) {
      setRejected(
        `В одной загрузке — не более ${BOUNDS.maxFilterDocuments} файлов общим размером до ${formatBytes(MAX_UPLOAD_BYTES)}. Разделите файлы на несколько загрузок.`,
      )
      return
    }
    setRejected(null)
    setBusy(true)
    // A half that was not asked for must not go on showing the error of an earlier try.
    if (files.length === 0) upload.reset()
    if (sources.length === 0) ingest.reset()
    const sent = async (rows: readonly Draft[], request: Promise<{ job_id: string }>) => {
      const submitted = new Set(rows.map(({ id }) => id))
      try {
        const accepted = await request
        setDrafts((current) => current.filter(({ id }) => !submitted.has(id)))
        onAccepted(accepted.job_id)
      } catch {
        // Keep these drafts: a rejected request admitted no job.
      }
    }
    try {
      if (files.length > 0) {
        await sent(files, upload.mutateAsync(files.map(({ file, title }) => ({ file, title }))))
      }
      if (sources.length > 0) {
        await sent(
          sources,
          ingest.mutateAsync({
            sources: sources.map(({ uri }) => uri),
            titles: sourceTitles(sources),
          }),
        )
      }
    } finally {
      setBusy(false)
    }
  }

  return {
    drafts,
    add,
    addSources,
    retitle,
    remove,
    clear: () => {
      setDrafts([])
      setRejected(null)
      upload.reset()
      ingest.reset()
    },
    submit,
    busy,
    rejected,
    /** What was refused, one entry per transport: the two fail for different reasons. */
    failures: [
      ...(upload.isError ? [{ title: 'Файл не загрузился', error: upload.error }] : []),
      ...(ingest.isError ? [{ title: 'Файлы из папки не добавились', error: ingest.error }] : []),
    ],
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
