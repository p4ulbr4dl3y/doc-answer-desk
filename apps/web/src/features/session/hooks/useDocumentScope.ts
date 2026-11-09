import type { useNavigate } from '@tanstack/react-router'
import { useMemo } from 'react'

import type { useDocuments } from '@/api/queries'
import { documentOption } from '@/lib/format'
import { KEEP_PLACE } from '@/lib/nav'
import type { ChatSearch } from '@/lib/search'
import { BOUNDS } from '@/lib/wire'

/**
 * The documents a dialogue is asked about, kept in the address bar.
 *
 * The composer is the same on the session screen and on a fresh question: the chips it
 * shows are the `docs` parameter, so a dialogue narrowed to one document can be linked,
 * reloaded and reopened, and the picker, the chips and the index all name a document the
 * same way (`lib/format`). Asking with documents narrows the search by default — "ask these
 * documents" is the whole point of naming them — but the reader can say otherwise.
 */
export function useDocumentScope({
  sessionId,
  navigate,
  docs: rawDocs,
  strict: rawStrict,
  text,
  corpus,
}: {
  sessionId: string
  navigate: ReturnType<typeof useNavigate>
  docs: string[] | undefined
  strict: boolean | undefined
  text: string
  corpus: ReturnType<typeof useDocuments>
}) {
  const docs = rawDocs ?? []
  // One mapping for every document row: the picker, the chips and the index all name a
  // document the same way (`lib/format`).
  const options = useMemo(
    () => (corpus.data?.documents ?? []).map(documentOption),
    [corpus.data?.documents],
  )
  const chosen = docs.map(
    (id) => options.find((option) => option.id === id) ?? { id, name: 'Документ' },
  )
  const strict = docs.length > 0 && rawStrict !== false

  /**
   * Every change to what is asked keeps the question as typed: narrowing is a change of
   * scope, not a reset of the draft, and a reader who names a document mid-sentence must
   * not lose the sentence.
   */
  function narrow(patch: ChatSearch) {
    void navigate({
      to: '/chat/$sessionId',
      params: { sessionId },
      search: (prev) => ({ ...prev, q: text.trim() || undefined, ...patch }),
      ...KEEP_PLACE,
    })
  }

  /**
   * The scope is a list on the wire, so it is bounded like every other list on the wire:
   * the server refuses a longer one, and a picker that let the reader build it built a
   * request that could only fail. `full` says so before the refusal, in the composer.
   */
  const full = docs.length >= BOUNDS.maxFilterDocuments

  function addDocument(id: string) {
    if (full || docs.includes(id)) return
    narrow({ docs: [...docs, id] })
  }

  function removeDocument(id: string) {
    const rest = docs.filter((value) => value !== id)
    narrow({ docs: rest.length > 0 ? rest : undefined })
  }

  return { docs, options, chosen, strict, full, narrow, addDocument, removeDocument }
}
