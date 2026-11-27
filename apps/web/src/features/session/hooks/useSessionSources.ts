import { useMemo } from 'react'

import type { LiveTurn } from '@/api/queries'
import type { Citation, SessionMessage } from '@/api/types'
import type { DocumentRef } from '@/components/Answer'
import type { SourceMeta } from '@/components/VerificationDock'
import { citationKey } from '@/lib/citation'

/**
 * The names and numbers a citation is drawn with, from the citation itself.
 *
 * A citation used to store an id and nothing else, so this hook named documents from the
 * loaded corpus page and looked the rest up one request at a time. The server now sends
 * `document_title` and `page_count` with the citation; an empty name is the honest
 * «removed or reindexed». Names and page counts arrive together: a citation to a one-page
 * document must not print «стр. 1».
 */
export function useSessionSources({
  shown,
  fromLive,
  live,
}: {
  shown: SessionMessage[]
  fromLive: Citation[]
  live: LiveTurn | null
}) {
  // Every citation carries its document's name, its page count and the sentence it was
  // cited for, so this screen asks the server nothing. It used to fire one `GET /pages`
  // per document outside the loaded corpus page: a dialogue with twelve sources made
  // twelve requests for two values the answer had already been given.
  const documents = useMemo(() => {
    const refs = new Map<string, DocumentRef>()
    const add = (citation: Citation, live: boolean) => {
      const known = refs.get(citation.document_id)
      // A named citation always wins: a fragment of the live turn arrives before the answer
      // has named anything, and it must not decide the name for everyone after it.
      if (known && known.title) return
      if (known && !live) return
      // An unnamed citation in the journal is a document the index no longer has — the
      // server names every citation it can name (ADR-0096). An unnamed fragment of a live
      // turn is different: the answer has not spoken yet, and the panel waits for it.
      refs.set(citation.document_id, {
        title: citation.document_title || null,
        missing: !live && !citation.document_title,
        unnamed: live && !citation.document_title,
        pages: citation.page_count,
      })
    }
    for (const message of shown)
      for (const citation of message.citations ?? []) add(citation, false)
    for (const citation of fromLive) add(citation, true)
    return refs
  }, [shown, fromLive])

  // Tabs are links: the same dialogue can be reopened with both sources on screen.
  const byKey = useMemo(() => {
    const map = new Map<string, Citation>()
    const register = (citation: Citation) => {
      map.set(citationKey(citation), citation)
      const legacyKey = `${citation.document_id}:${citation.page_from}:${citation.page_to}`
      if (!map.has(legacyKey)) map.set(legacyKey, citation)
    }
    for (const message of shown) {
      for (const citation of message.citations ?? []) register(citation)
    }
    for (const citation of fromLive) register(citation)
    return map
  }, [shown, fromLive])

  // The number the answer printed (`[1]`), the question that found the fragment and the
  // sentence that cited it: the panel says which source this is in the numbering on screen,
  // and shows the claim the fragment has to answer. Numbering is the answer's own list, so
  // it matches the sources below the answer even when several answers are open.
  const sourceMeta = useMemo(() => {
    const meta = new Map<string, SourceMeta>()
    // The claim comes with the citation: the server cut that sentence with the same rules
    // that decided where the answer's sentences ended. Re-cutting it here produced a
    // second, slightly different sentence — `parseAnswer` had already removed the markers,
    // so the boundary was being reconstructed from text that no longer showed it.
    const number = (citations: readonly Citation[], question: string) => {
      citations.forEach((citation, index) => {
        const item: SourceMeta = citation.claim
          ? { number: index + 1, question, claim: citation.claim }
          : { number: index + 1, question }
        meta.set(citationKey(citation), item)
        const legacyKey = `${citation.document_id}:${citation.page_from}:${citation.page_to}`
        if (!meta.has(legacyKey)) meta.set(legacyKey, item)
      })
    }
    let question = ''
    for (const message of shown) {
      if (message.role === 'user') {
        question = message.text
        continue
      }
      number(message.citations ?? [], question)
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
    const question = live?.query ?? ''
    answer.citations.forEach((citation, index) => {
      const item: SourceMeta = citation.claim
        ? { number: index + 1, question, claim: citation.claim }
        : { number: index + 1, question }
      meta.set(citationKey(citation), item)
      const legacyKey = `${citation.document_id}:${citation.page_from}:${citation.page_to}`
      if (!meta.has(legacyKey)) meta.set(legacyKey, item)
    })
    return meta
  }, [live?.answer?.answer, live?.query])

  const panelMeta = useMemo(() => new Map([...sourceMeta, ...liveMeta]), [sourceMeta, liveMeta])

  return { documents, byKey, panelMeta }
}
