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
  | { to: '/quality' }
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

/**
 * Screens and empty states, in the order a reader reaches for them.
 *
 * `canQuality` is the reader's own right to the desk (`feedback:read`), not a screen size:
 * the palette is one list, so it must not offer a destination the masthead hides from the
 * same key.
 */
export function actionItems(input: { canQuality?: boolean } = {}): PaletteItem[] {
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
    ...(input.canQuality === true
      ? [
          // The desk is a section only a specialist opens, so the palette lists it in the
          // same place the masthead does — after the corpus and only for a key that may read
          // the queue. A row that leads to a refusal is a promise the palette cannot keep.
          {
            id: 'action:quality',
            kind: 'action' as const,
            title: 'Служба качества',
            subtitle: 'Очередь обращений и разъяснения',
            target: { to: '/quality' as const },
          },
        ]
      : []),
    // The theme lives here for the keyboard and for a phone, where the masthead is gone.
    // It is a preference, not a place: three rows of it stood under the four destinations
    // and pushed the first document past the fold, so the palette opened on settings
    // rather than on what it is for. The rows stay (ADR-0039) and are found by their own
    // word — `найтиТему` — instead of occupying the top of the list.
    ...(['light', 'dark', 'system'] as Theme[]).map((value) => ({
      id: `action:theme:${value}`,
      kind: 'action' as const,
      title: `Тема: ${THEME_LABELS[value].toLowerCase()}`,
      target: { run: 'theme' as const, value },
    })),
  ]
}

/**
 * What the palette shows for a query.
 *
 * An empty query is a menu: the four destinations, then the documents and the dialogues.
 * The theme is a preference, not a destination — three rows of it stood where the list
 * should start and pushed the first document below the fold — so it appears once the query
 * names it («тема», «тёмная»). The rows themselves stay (ADR-0039): the keyboard reaches
 * them by their word instead of stepping over them on the way to everything else.
 */
export function paletteRows(query: string, items: readonly PaletteItem[]): PaletteItem[] {
  return query.trim().length > 0 ? [...items] : items.filter((item) => !isTheme(item))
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
  canQuality?: boolean
}): PaletteItem[] {
  return [
    ...actionItems({ canQuality: input.canQuality }),
    ...documentItems(input.documents),
    ...sessionItems(input.sessions),
  ]
}

/** A row that changes a preference rather than going anywhere. */
function isTheme(item: PaletteItem): boolean {
  return 'run' in item.target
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
