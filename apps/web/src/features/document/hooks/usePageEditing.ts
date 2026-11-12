import type { CorrectionPage } from '@/api/types'

import type { PageEditing } from '../components/ReadingList'

import type { useDocumentFind } from './useDocumentFind'
import type { usePageEditor } from './usePageEditor'

/**
 * The bookkeeping both readings of a page need — the column and the split.
 *
 * One object, built in one place: two copies of these fourteen wires drift, and the split
 * pane and the single column then disagree about which page is being edited or which blocks
 * a citation marked. A hook rather than a literal in the route keeps the route a description
 * of the screen instead of a list of its plumbing.
 */
export function usePageEditing({
  allowed,
  documentId,
  editor,
  correctionsByPage,
  find,
  citedBlocks,
  mode,
  scanAvailable,
  onModeChange,
}: {
  allowed: boolean
  documentId: string
  editor: ReturnType<typeof usePageEditor>
  /** The stored layout of every corrected page, keyed by page index. */
  correctionsByPage: Map<number, CorrectionPage>
  find: ReturnType<typeof useDocumentFind>
  /** The blocks the citation that opened this page named; empty for a link that names none. */
  citedBlocks?: readonly string[]
  mode: PageEditing['mode']
  scanAvailable: boolean
  onModeChange: (mode: PageEditing['mode']) => void
}): PageEditing {
  return {
    allowed,
    editing: editor.editing,
    correctionsByPage,
    saving: editor.saving,
    restoring: editor.restoring,
    rereading: editor.rereading,
    rereadLabel: editor.rereadLabel,
    rereadTitle: editor.rereadTitle,
    seed: editor.seed,
    query: find.query,
    // A citation link names the blocks its fragment was cut from; the page marks them so
    // the reader lands on the passage instead of on the top of a page.
    citedBlocks,
    mode,
    scanAvailable,
    documentId,
    onModeChange,
    onOpenEditor: editor.openEditor,
    onSave: editor.savePage,
    onCancel: editor.closeEditor,
    onReload: editor.reloadPage,
    onRestore: editor.restorePage,
    onReread: editor.readAgain,
    isDirty: editor.isDirty,
    onDirtyChange: editor.setIsDirty,
    leaveGuard: editor.leaveGuard,
    onRegisterSave: editor.registerSave,
    onSaveCurrent: editor.saveCurrent,
    region: editor.region,
    regionBusy: editor.recognizing,
    regionError: editor.recognizeError,
    regionTexts: editor.recognizing
      ? []
      : (editor.recognizeData?.blocks ?? []).map((block) => block.text),
    onReadRegion: editor.readRegion,
    onDismissRegion: editor.dismissRegion,
  }
}
