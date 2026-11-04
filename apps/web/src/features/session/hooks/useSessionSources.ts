import { useMemo } from 'react'

import type { LiveTurn, useDocuments } from '@/api/queries'
import { useDocumentLookup } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'
import type { DocumentRef } from '@/components/Answer'
import type { SourceMeta } from '@/components/VerificationDock'
import { claimsOf, parseAnswer } from '@/lib/answer'
import { citationKey } from '@/lib/citation'
import { documentName } from '@/lib/format'

/**
 * The names and numbers a citation is drawn with — and the only page of the corpus that is
 * fetched to know them.
 *
 * A citation stores an id, not a name. A document on the loaded corpus page is named from
 * there; one outside it is looked up once, and an empty answer is the honest «removed or
 * reindexed». Names and page counts arrive together: a citation to a one-page document must
 * not print «стр. 1», and the answer does not fetch the document to find that out.
 */
export function useSessionSources({
  shown,
  fromLive,
  live,
  corpus,
}: {
  shown: SessionMessage[]
  fromLive: Citation[]
  live: LiveTurn | null
  corpus: ReturnType<typeof useDocuments>
}) {
  const known = useMemo(() => {
    const refs = new Map<string, { title: string; pages: number }>()
    for (const document of corpus.data?.documents ?? []) {
      refs.set(document.document_id, {
        // The document screen names a page by the heading the OCR read; a citation tab
        // that used the upload's file name instead would look like another document.
        title: document.heading?.trim() || documentName(document),
        pages: document.page_to - document.page_from + 1,
      })
    }
    return refs
  }, [corpus.data?.documents])

  const unknown = useMemo(() => {
    // Wait for the corpus page: otherwise every citation is "unknown" for one render and a
    // long dialogue fires a request per document before the names arrive.
    if (corpus.isPending) return []
    const ids = new Set<string>()
    for (const message of shown) {
      for (const citation of message.citations) {
        if (!known.has(citation.document_id)) ids.add(citation.document_id)
      }
    }
    for (const citation of fromLive) {
      if (!known.has(citation.document_id)) ids.add(citation.document_id)
    }
    return [...ids]
  }, [shown, fromLive, known, corpus.isPending])

  const lookups = useDocumentLookup(unknown)
  const documents = useMemo(() => {
    const refs = new Map<string, DocumentRef>()
    for (const [documentId, ref] of known) {
      refs.set(documentId, { title: ref.title, missing: false, pages: ref.pages })
    }
    unknown.forEach((documentId, index) => {
      const data = lookups[index]?.data
      if (!data) {
        refs.set(documentId, { title: null, missing: false })
      } else if (data.page_count === 0) {
        refs.set(documentId, { title: null, missing: true })
      } else {
        refs.set(documentId, {
          title: data.heading?.trim() || documentName(data),
          missing: false,
          pages: data.page_count,
        })
      }
    })
    return refs
  }, [known, unknown, lookups])

  // Tabs are links: the same dialogue can be reopened with both sources on screen.
  const byKey = useMemo(() => {
    const map = new Map<string, Citation>()
    for (const message of shown) {
      for (const citation of message.citations) map.set(citationKey(citation), citation)
    }
    for (const citation of fromLive) map.set(citationKey(citation), citation)
    return map
  }, [shown, fromLive])

  // The number the answer printed (`[1]`), the question that found the fragment and the
  // sentence that cited it: the panel says which source this is in the numbering on screen,
  // and shows the claim the fragment has to answer. Numbering is the answer's own list, so
  // it matches the sources below the answer even when several answers are open.
  const sourceMeta = useMemo(() => {
    const meta = new Map<string, SourceMeta>()
    const number = (citations: readonly Citation[], question: string, text: string) => {
      const claims = claimsOf(parseAnswer(text, citations))
      citations.forEach((citation, index) => {
        const claim = claims.get(index + 1)
        meta.set(
          citationKey(citation),
          claim ? { number: index + 1, question, claim } : { number: index + 1, question },
        )
      })
    }
    let question = ''
    for (const message of shown) {
      if (message.role === 'user') {
        question = message.text
        continue
      }
      number(message.citations, question, message.text)
    }
    // Hits a live turn showed but its answer did not cite have no number in the answer:
    // they are still readable, and the panel says only what it knows.
    return meta
  }, [shown])

  // The same, for the turn still arriving: it is one message, so it is cheap to redo on
  // every token, and the settled log above is not walked again for it.
  const liveMeta = useMemo(() => {
    const meta = new Map<string, SourceMeta>()
    const answer = live?.answer?.answer
    if (!answer) return meta
    const claims = claimsOf(parseAnswer(answer.text, answer.citations))
    answer.citations.forEach((citation, index) => {
      const claim = claims.get(index + 1)
      const question = live?.query ?? ''
      meta.set(
        citationKey(citation),
        claim ? { number: index + 1, question, claim } : { number: index + 1, question },
      )
    })
    return meta
  }, [live?.answer?.answer, live?.query])

  const panelMeta = useMemo(() => new Map([...sourceMeta, ...liveMeta]), [sourceMeta, liveMeta])

  return { documents, byKey, panelMeta }
}
