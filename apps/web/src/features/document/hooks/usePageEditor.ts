import { useBlocker } from '@tanstack/react-router'
import { useCallback, useEffect, useRef, useState } from 'react'

import {
  useDeletePageLayout,
  usePutPageLayout,
  useRecognizeRegion,
  useReindexDocument,
  useRereadPage,
  useThoroughReading,
} from '@/api/queries'
import type { PageLayoutBody } from '@/api/types'
import type { RegionBox } from '@/lib/region'
import { rereadPageLabel, rereadPageTitle } from '@/lib/reading'
import { regionDraft } from '@/lib/region'
import type { DraftBlock } from '@/lib/corrections'
import { scrollBehavior } from '@/lib/scroll'

/**
 * One page at a time is what a person corrects (ADR-0044), so the editor has one page's
 * state: which page is open, the lines a region read lent it, and the rectangle being read.
 *
 * Saving is a value, not a throw: a refused save (409, a lost connection) is something the
 * page prints in place, and the caller must be able to keep the draft.
 */
export function usePageEditor({
  documentId,
  correctionsByPage,
  refetchReview,
}: {
  documentId: string
  correctionsByPage: Map<number, { revision: number }>
  refetchReview: () => void
}) {
  const putLayout = usePutPageLayout(documentId)
  const recognize = useRecognizeRegion(documentId)
  const rereadPage = useRereadPage(documentId)
  const thorough = useThoroughReading()
  const restoreLayout = useDeletePageLayout(documentId)
  const reindex = useReindexDocument(documentId)

  /** One page at a time: a page is the unit a person corrects (ADR-0044). */
  const [editing, setEditing] = useState<number | null>(null)
  /** Whether the active page draft has unsaved changes. */
  const [isDirty, setIsDirty] = useState(false)
  const saveRef = useRef<(() => Promise<void>) | null>(null)
  const unsaved = editing !== null && isDirty

  useEffect(() => {
    if (!unsaved) return
    function onBeforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault()
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [unsaved])

  // Leaving the document, shifting its page window, or switching `view` (`scan` / `split`)
  // unmounts `<PageEditor>` and would drop an unsaved draft unless confirmed.
  const blocker = useBlocker({
    disabled: !unsaved,
    enableBeforeUnload: false,
    withResolver: true,
    shouldBlockFn: () => unsaved,
  })
  const leaveGuard =
    blocker.status === 'blocked'
      ? { confirm: () => blocker.proceed(), cancel: () => blocker.reset() }
      : null

  const registerSave = useCallback((fn: (() => Promise<void>) | null) => {
    saveRef.current = fn
  }, [])

  const saveCurrent = useCallback(async () => {
    if (saveRef.current) {
      await saveRef.current()
    }
  }, [])
  /** The specific block to focus upon entering the editor, keeping the reader in place. */
  const [targetBlockId, setTargetBlockId] = useState<string | null>(null)
  /** The rectangle a person drew on the scan and the read that answers it, one page's. */
  const [region, setRegion] = useState<{ index: number; box: RegionBox } | null>(null)
  /** Lines waiting for the editor: they are not on the page until it saves. */
  const [seed, setSeed] = useState<{ index: number; blocks: DraftBlock[] } | null>(null)

  /** Write one page and say which revision it became; a refusal is a value, not a throw. */
  async function savePage(index: number, body: PageLayoutBody) {
    try {
      const layout = await putLayout.mutateAsync({ index, body })
      if (layout.reindex_required) {
        // The page is saved even when the search rebuild refuses; the refusal is printed
        // beside the document and can be retried without losing the correction.
        try {
          await reindex.mutateAsync()
        } catch {
          // Rendered by the document screen through `reindexError`.
        }
      }
      return { saved: true as const, revision: layout.revision }
    } catch (error) {
      return { saved: false as const, error }
    }
  }

  /**
   * Read a rectangle of a scan.
   *
   * One gesture is one act: drawing the box asks the question, so there is no second
   * «прочитать» to press. Nothing is written — the answer waits in the scan pane until a
   * person puts it into the editor.
   */
  function readRegion(index: number, box: RegionBox) {
    setSeed(null)
    setRegion({ index, box })
    recognize.mutate({ index, box })
  }

  /** Hand the read lines to the editor of the page they were cut from. */
  function insertRegion(index: number) {
    const blocks = regionDraft(recognize.data?.blocks ?? [], `${index}:${region?.box.y0 ?? 0}`)
    if (blocks.length === 0) return
    setSeed({ index, blocks })
    setEditing(index)
    setRegion(null)
    recognize.reset()
  }

  function closeEditor() {
    const blockId = targetBlockId
    setEditing(null)
    setSeed(null)
    setTargetBlockId(null)
    setIsDirty(false)
    saveRef.current = null
    // If a specific block was targeted and fell out of view, keep it visible;
    // never force-scroll the whole page card.
    if (blockId) {
      requestAnimationFrame(() => {
        const target =
          document.getElementById(`block-${blockId}`) ??
          document.querySelector(`[data-block-id="${CSS.escape(blockId)}"]`)
        if (target) {
          const rect = target.getBoundingClientRect()
          const inView = rect.top >= 0 && rect.bottom <= window.innerHeight
          if (!inView) {
            target.scrollIntoView({ block: 'nearest', behavior: scrollBehavior() })
          }
        }
      })
    }
  }

  /** Open the editor on one page, optionally jumping to a specific block. */
  function openEditor(index: number, blockId?: string) {
    setSeed(null)
    setTargetBlockId(blockId ?? null)
    setEditing(index)
  }

  function dismissRegion() {
    setRegion(null)
    recognize.reset()
  }

  function reloadPage() {
    setEditing(null)
    refetchReview()
  }

  /**
   * Read one page again with the engine, in place.
   *
   * The page becomes the machine's new reading; the editor's draft was the old one, so it
   * goes with it — which is why the editor offers this only while the draft is untouched.
   */
  function readAgain(index: number) {
    return async () => {
      await rereadPage.mutateAsync(index)
    }
  }

  /** Take a page back to the machine's reading, or nothing when it is already the machine's. */
  function restorePage(index: number) {
    const revision = correctionsByPage.get(index)?.revision ?? 0
    if (revision === 0) return undefined
    return async () => {
      const layout = await restoreLayout.mutateAsync({ index, expectedRevision: revision })
      if (layout.reindex_required) {
        try {
          await reindex.mutateAsync()
        } catch {
          // Rendered by the document screen through `reindexError`.
        }
      }
      setEditing(null)
    }
  }

  return {
    editing,
    targetBlockId,
    seed,
    region,
    isDirty,
    setIsDirty,
    leaveGuard,
    registerSave,
    saveCurrent,
    openEditor,
    closeEditor,
    reloadPage,
    savePage,
    readRegion,
    insertRegion,
    dismissRegion,
    readAgain,
    restorePage,
    saving: putLayout.isPending || reindex.isPending,
    restoring: restoreLayout.isPending,
    rereading: rereadPage.isPending,
    rereadLabel: rereadPageLabel(thorough),
    rereadTitle: rereadPageTitle(thorough),
    reindexing: reindex.isPending,
    reindexed: reindex.data?.chunks ?? null,
    reindexError: reindex.error,
    retryReindex: () => reindex.mutate(),
    recognizing: recognize.isPending,
    recognizeData: recognize.data,
    recognizeError: recognize.error,
  }
}
