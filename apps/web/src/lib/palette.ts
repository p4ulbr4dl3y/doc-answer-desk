/**
 * The command palette's data and ranking: pure, deterministic, no fetching.
 *
 * The palette speeds up navigation, it does not search content. Everything it shows is a
 * document, a dialogue or an action the app already knows about, so the same query that
 * typed a name finds the same row every time instead of "guessing" with a fuzzy score.
 */

import type { DocumentInfo, SessionInfo } from '@/api/types'
import { documentOption, formatDate } from '@/lib/format'
import { rankBy } from '@/lib/rank'
import { THEME_LABELS } from '@/lib/theme'
import type { Theme } from '@/lib/theme'

export type PaletteKind = 'action' | 'document' | 'session'

/** A discriminated destination, so a screen narrows a route instead of casting a path. */
export type PaletteTarget =
  | { to: '/' }
  | { to: '/search' }
  | { to: '/corpus' }
  | { to: '/queue' }
  | { to: '/corpus/$documentId'; documentId: string }
  | { to: '/chat/$sessionId'; sessionId: string }
  /** Not a place: a preference the reader changes far more often than they navigate. */
  | { run: 'theme'; value: Theme }

export type PaletteItem = {
  id: string
  kind: PaletteKind
  title: string
  subtitle?: string
  target: PaletteTarget
}

export const PALETTE_GROUPS: Record<PaletteKind, string> = {
  action: 'Действия',
  document: 'Документы',
  session: 'Диалоги',
}

/** Screens and empty states, in the order a reader reaches for them. */
export function actionItems(): PaletteItem[] {
  return [
    { id: 'action:new-chat', kind: 'action', title: 'Новый диалог', target: { to: '/' } },
    {
      id: 'action:upload',
      kind: 'action',
      title: 'Загрузить документы',
      target: { to: '/queue' },
    },
    {
      id: 'action:search',
      kind: 'action',
      title: 'Поиск по тексту',
      target: { to: '/search' },
    },
    {
      id: 'action:corpus',
      kind: 'action',
      title: 'Все документы',
      target: { to: '/corpus' },
    },
    // The theme lives here for the keyboard and for a phone, where the masthead is gone.
    ...(['light', 'dark', 'system'] as Theme[]).map((value) => ({
      id: `action:theme:${value}`,
      kind: 'action' as const,
      title: `Тема: ${THEME_LABELS[value].toLowerCase()}`,
      target: { run: 'theme' as const, value },
    })),
  ]
}

export function documentItems(documents: readonly DocumentInfo[]): PaletteItem[] {
  return documents.map((document) => {
    // The palette names a document the way every other list does (`lib/format`): the title
    // the OCR found, else its heading, else the file it came from.
    const row = documentOption(document)
    return {
      id: `document:${document.document_id}`,
      kind: 'document',
      title: row.name,
      // The file name is only worth a second line when it says something the title does not.
      subtitle: row.meta && row.meta !== row.name ? row.meta : undefined,
      target: { to: '/corpus/$documentId', documentId: document.document_id },
    }
  })
}

export function sessionItems(sessions: readonly SessionInfo[]): PaletteItem[] {
  return sessions.map((session) => ({
    id: `session:${session.session_id}`,
    kind: 'session',
    title: session.title || 'Диалог без названия',
    subtitle: formatDate(session.started_at),
    target: { to: '/chat/$sessionId', sessionId: session.session_id },
  }))
}

export function paletteItems(input: {
  documents: readonly DocumentInfo[]
  sessions: readonly SessionInfo[]
}): PaletteItem[] {
  return [...actionItems(), ...documentItems(input.documents), ...sessionItems(input.sessions)]
}

/** The palette ranks titles the way every other list does: one rule, in `lib/rank`. */
export function rankItems(query: string, items: readonly PaletteItem[]): PaletteItem[] {
  // A printed line is searchable: the second line is the file a document came from, and a
  // person who knows the file by name will type that. A title match still outranks it.
  return [...rankBy(query, items, (item) => [item.title, item.subtitle ?? ''])]
}

/** Group a ranked list without reordering it inside a group. */
export function groupItems(
  items: readonly PaletteItem[],
): { kind: PaletteKind; label: string; items: PaletteItem[] }[] {
  const order: PaletteKind[] = ['action', 'document', 'session']
  return order
    .map((kind) => ({
      kind,
      label: PALETTE_GROUPS[kind],
      items: items.filter((item) => item.kind === kind),
    }))
    .filter((group) => group.items.length > 0)
}

export const PALETTE_EVENT = 'ocrrag:palette'

/** Open the palette from anywhere: the header hint and the shortcut share one path. */
export function openPalette(): void {
  window.dispatchEvent(new Event(PALETTE_EVENT))
}
