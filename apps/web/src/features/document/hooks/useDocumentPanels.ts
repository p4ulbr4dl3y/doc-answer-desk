import { useEffect, useRef, useState } from 'react'

import { useDismiss } from '@/hooks/useDismiss'
import { usePanelAnchor } from '@/hooks/usePanelAnchor'

/**
 * The two popovers of the document's tools: the page jump and the contents.
 *
 * They are one state because they are one decision: opening either closes the other, one
 * click outside closes both, and Escape returns the keyboard to the button that opened the
 * panel rather than dropping the reader at the top of the document.
 */
export function useDocumentPanels() {
  const [pagesOpen, setPagesOpen] = useState(false)
  const [outlineOpen, setOutlineOpen] = useState(false)
  const pagesRef = useRef<HTMLDivElement>(null)
  const pagesButtonRef = useRef<HTMLButtonElement>(null)
  const outlineButtonRef = useRef<HTMLButtonElement>(null)
  const outlinePanelRef = useRef<HTMLDivElement>(null)

  const pagesAnchor = usePanelAnchor(pagesButtonRef, pagesOpen)
  const outlineAnchor = usePanelAnchor(outlineButtonRef, outlineOpen)

  useDismiss(pagesOpen, () => setPagesOpen(false), [pagesRef, pagesButtonRef])
  useDismiss(outlineOpen, () => setOutlineOpen(false), [outlinePanelRef, outlineButtonRef])

  useEffect(() => {
    if (!pagesOpen) return
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setPagesOpen(false)
      pagesButtonRef.current?.focus()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [pagesOpen])

  return {
    pagesOpen,
    setPagesOpen,
    pagesRef,
    pagesButtonRef,
    pagesAnchor,
    outlineOpen,
    setOutlineOpen,
    outlineButtonRef,
    outlinePanelRef,
    outlineAnchor,
  }
}
