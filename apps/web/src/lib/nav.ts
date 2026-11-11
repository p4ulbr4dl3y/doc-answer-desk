/**
 * Changing what the screen shows, not where the reader is.
 *
 * The router resets the window to the top after every navigation it commits, which is right
 * for a new screen and wrong for a new reading state on the same one: opening a source, turning
 * a page or adding a document to a question all threw the reader back to the top of the answer
 * they were reading. A screen that navigates to itself asks for these options instead.
 */
export const KEEP_PLACE = { resetScroll: false, replace: true } as const

/** Where a dialogue was left, for the reload that will look for it. */
const PLACE_KEY = 'ocrrag:place'
/** Where a document was left, for the reload that will look for it. */
const DOC_PLACE_KEY = 'ocrrag:doc-place'
/** Unsent composer drafts for this tab, keyed by screen (`new` or `session:<id>`). */
const DRAFTS_KEY = 'ocrrag:drafts'
const MAX_DRAFTS = 20

type PlaceStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

type Place = { sessionId: string; y: number }

export type DocumentPlace = {
  documentId: string
  y: number
  paneY?: number
}

/**
 * A reload is the same reading, a navigation is a new one.
 *
 * Opening a dialogue from the list asks for its latest turn. Reloading the dialogue that is
 * already open asks for the paragraph the reader was in — and the browser does not restore it
 * here, because this page is a router that owns the window: what it restores is the top.
 */
export function isReload(navigationType: string | undefined): boolean {
  return navigationType === 'reload'
}

export function currentNavigationType(): string | undefined {
  if (typeof performance === 'undefined') return undefined
  return (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined)
    ?.type
}

/** Remember the place under this dialogue's name, for this tab only. */
export function rememberPlace(store: PlaceStore, place: Place): void {
  try {
    store.setItem(PLACE_KEY, JSON.stringify(place))
  } catch {
    // A full or blocked storage is not a reason to break the page it is leaving.
  }
}

/**
 * Take the place back — once. A place belongs to the reload that asked for it; leaving it
 * behind would restore the reader to it on a next visit that wanted the latest turn.
 */
export function takePlace(store: PlaceStore, sessionId: string): number | null {
  try {
    const raw = store.getItem(PLACE_KEY)
    if (!raw) return null
    store.removeItem(PLACE_KEY)
    const place = JSON.parse(raw) as Partial<Place>
    if (place.sessionId !== sessionId) return null
    const y = typeof place.y === 'number' && Number.isFinite(place.y) ? place.y : 0
    return y > 0 ? y : null
  } catch {
    return null
  }
}

/** Remember where a document was being read (window scroll and optional split-pane scroll). */
export function rememberDocumentPlace(store: PlaceStore, place: DocumentPlace): void {
  try {
    store.setItem(DOC_PLACE_KEY, JSON.stringify(place))
  } catch {
    // A full or blocked storage is not a reason to break the page it is leaving.
  }
}

/** Take a document's reading position back once, for the reload of that document. */
export function takeDocumentPlace(
  store: PlaceStore,
  documentId: string,
): { y: number; paneY?: number } | null {
  try {
    const raw = store.getItem(DOC_PLACE_KEY)
    if (!raw) return null
    store.removeItem(DOC_PLACE_KEY)
    const place = JSON.parse(raw) as Partial<DocumentPlace>
    if (place.documentId !== documentId) return null
    const y = typeof place.y === 'number' && Number.isFinite(place.y) ? Math.max(0, place.y) : 0
    const paneY =
      typeof place.paneY === 'number' && Number.isFinite(place.paneY) && place.paneY > 0
        ? place.paneY
        : undefined
    return y > 0 || paneY !== undefined ? { y, paneY } : null
  } catch {
    return null
  }
}

/** Read an unsent composer draft for this tab. */
export function readDraft(store: PlaceStore, key: string): string {
  try {
    const raw = store.getItem(DRAFTS_KEY)
    if (!raw) return ''
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return ''
    const value = (parsed as Record<string, unknown>)[key]
    return typeof value === 'string' ? value : ''
  } catch {
    return ''
  }
}

/** Save or clear an unsent composer draft for this tab, keeping at most `MAX_DRAFTS` keys. */
export function writeDraft(store: PlaceStore, key: string, value: string): void {
  try {
    const raw = store.getItem(DRAFTS_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : null
    const next: Record<string, string> =
      parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        ? { ...(parsed as Record<string, string>) }
        : {}
    delete next[key]
    if (value.trim().length > 0) {
      next[key] = value
    }
    const entries = Object.entries(next)
      .filter(([, text]) => typeof text === 'string' && text.trim().length > 0)
      .slice(-MAX_DRAFTS)
    if (entries.length === 0) {
      store.removeItem(DRAFTS_KEY)
      return
    }
    store.setItem(DRAFTS_KEY, JSON.stringify(Object.fromEntries(entries)))
  } catch {
    // A refused storage still keeps the typed question in memory for this render.
  }
}
