import { useState } from 'react'

import {
  useDeleteDocument,
  useDocumentOriginal,
  useRereadDocument,
  useThoroughReading,
  useUpdateDocumentMeta,
} from '@/api/queries'
import { saveAs } from '@/lib/download'

/**
 * The document as a whole: its name, its deletion, and the one re-read that costs minutes.
 *
 * A re-read of the whole document is a job, not a request (ADR-0044): it is asked for in
 * place, twice, and then the queue is where it is watched and cancelled. Pages a person
 * corrected are skipped by the server and counted, which is why the count is part of the
 * question rather than a footnote to it.
 */
export function useDocumentActions({
  documentId,
  title,
  fileName,
  onDeleted,
}: {
  documentId: string
  title: string
  /** The stored file name: the original keeps the name it arrived with (ADR-0109). */
  fileName: string
  onDeleted: () => Promise<void> | void
}) {
  const rename = useUpdateDocumentMeta()
  const remove = useDeleteDocument()
  const rereadDocument = useRereadDocument(documentId)
  const original = useDocumentOriginal(documentId)

  const [renaming, setRenaming] = useState(false)
  const [draft, setDraft] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  /** A re-read of the whole document costs minutes, so it is asked for in place, twice. */
  const [confirmReread, setConfirmReread] = useState(false)
  const [rereadQueued, setRereadQueued] = useState(false)
  /**
   * Whether the engine has a thorough reading to give, and whether this re-read asks for it
   * (ADR-0094). Off by default: over a whole document it costs many times the minutes, and
   * the engine's own choice is right for most pages. It is a choice made per re-read, here
   * and now — before an upload nobody knows which file will need it.
   */
  const thoroughOffered = useThoroughReading()
  const [thorough, setThorough] = useState(false)

  function startRename() {
    setDraft(title)
    setRenaming(true)
  }

  async function saveTitle() {
    const next = draft.trim()
    if (!next || rename.isPending) return
    if (next === title) {
      setRenaming(false)
      return
    }
    try {
      await rename.mutateAsync({ documentId, title: next })
      setRenaming(false)
    } catch {
      // The old name stays on screen; the failure is shown under the header.
    }
  }

  async function deleteDocument() {
    try {
      await remove.mutateAsync(documentId)
      await onDeleted()
    } catch {
      // Rendered below; the reader stays so the failure is visible next to the document.
    }
  }

  /**
   * Hand the whole document back to the engine.
   *
   * A job, not a request: 168 pages cost minutes, and the queue is where a long thing is
   * watched and cancelled. Pages a person corrected are skipped by the server and counted.
   */
  async function readDocumentAgain() {
    try {
      await rereadDocument.mutateAsync(thoroughOffered && thorough ? 'thorough' : 'auto')
    } catch {
      // The notice above says why; the question stays open so the answer is not thrown away.
      return
    }
    setConfirmReread(false)
    setThorough(false)
    setRereadQueued(true)
  }

  /**
   * Hand the file itself back to the reader.
   *
   * The answer is a paraphrase; the contract behind it is what a colleague is sent. The
   * name is the stored one, so the file that leaves is the file that arrived.
   */
  async function downloadOriginal() {
    try {
      saveAs(await original.mutateAsync(), fileName || title || documentId)
    } catch {
      // Rendered above the text: a download that did not happen must not look like one that did.
    }
  }

  return {
    downloadOriginal,
    downloading: original.isPending,
    downloadError: original.error,
    renaming,
    setRenaming,
    draft,
    setDraft,
    startRename,
    saveTitle,
    confirmDelete,
    setConfirmDelete,
    deleteDocument,
    deleting: remove.isPending,
    deleteError: remove.error,
    renamingPending: rename.isPending,
    renameError: rename.error,
    confirmReread,
    setConfirmReread,
    readDocumentAgain,
    thoroughOffered,
    thorough,
    setThorough,
    rereadQueued,
    rereadingDocument: rereadDocument.isPending,
    rereadError: rereadDocument.error,
  }
}
