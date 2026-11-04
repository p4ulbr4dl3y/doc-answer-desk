import { useEffect } from 'react'

/** What a tab says when a screen has not named itself yet. */
export const BASE_TITLE = 'Поиск и ответы по документам'

/**
 * A screen names its own tab: a corporate app is used in a strip of fifteen tabs and in
 * bookmarks months later, so the document's own name is the best answer to "which of
 * these is the contract?".
 */
export function usePageTitle(title?: string | null) {
  useEffect(() => {
    document.title = title?.trim() ? title : BASE_TITLE
    return () => {
      document.title = BASE_TITLE
    }
  }, [title])
}
