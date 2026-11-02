/**
 * The command palette's data and ranking: pure, deterministic, no fetching.
 *
 * The palette speeds up navigation, it does not search content. Everything it shows is a
 * document, a dialogue or an action the app already knows about, so the same query that
 * typed a name finds the same row every time instead of "guessing" with a fuzzy score.
 */

import type { DocumentInfo, SessionInfo } from '@/api/types'
import { fileName, formatDate } from '@/lib/format'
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
    const file = fileName(document.source_name || document.source)
    const title = document.title || file || 'Документ'
    return {
      id: `document:${document.document_id}`,
      kind: 'document',
      title,
      // The file name is only worth a second line when it says something the title does not.
      subtitle: file && file !== title ? file : undefined,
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

/**
 * 0 - the title starts with the query, 1 - one of its words does, 2 - it occurs inside.
 * -1 means the item is not a match. Lower is better.
 */
function score(title: string, query: string): number {
  const haystack = title.toLocaleLowerCase('ru')
  if (haystack.startsWith(query)) return 0
  if (haystack.split(/\s+/).some((word) => word.startsWith(query))) return 1
  return haystack.includes(query) ? 2 : -1
}

/**
 * Prefix beats a word prefix beats a substring; equal scores keep the order they came in,
 * which is already meaningful (actions first, newest dialogue before older ones). The sort
 * is stable by index, so the same input always renders the same list.
 */
export function rankItems(query: string, items: readonly PaletteItem[]): PaletteItem[] {
  const needle = query.trim().toLocaleLowerCase('ru')
  if (!needle) return [...items]
  return items
    .map((item, order) => ({ item, order, rank: score(item.title, needle) }))
    .filter((entry) => entry.rank >= 0)
    .sort((left, right) => left.rank - right.rank || left.order - right.order)
    .map((entry) => entry.item)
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
