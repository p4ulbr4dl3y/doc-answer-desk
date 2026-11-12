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

/** How often a scroll writes the place. A place is a position, not a transcript. */
export const PLACE_EVERY_MS = 250

/** How long a remembered place is worth returning to. */
const PLACE_TTL_MS = 30 * 60 * 1000

type Stamped<T> = T & { at: number }

function stamp<T extends object>(value: T): Stamped<T> {
  return { ...value, at: Date.now() }
}

function fresh(at: unknown): boolean {
  return typeof at === 'number' && Number.isFinite(at) && Date.now() - at < PLACE_TTL_MS
}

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

/** The entries this document has stood on, oldest first, and where in them it stands now. */
const trail: string[] = []
let cursor = -1

function entryKey(): string {
  if (typeof history === 'undefined') return ''
  const state = history.state as { key?: unknown; __TSR_key?: unknown } | null
  const key = state?.key ?? state?.__TSR_key
  return typeof key === 'string' ? key : ''
}

/**
 * The entries the router writes, recorded as it writes them.
 *
 * `replace` renames the entry the reader is on (a source dock opens that way), and `push`
 * adds one after it, dropping whatever Forward had left. Without this record the app cannot
 * tell a Back to an entry it has already stood on from an entry it has never seen — which is
 * why a screen could only ask whether the *document* had reloaded.
 */
function record(): void {
  if (typeof history === 'undefined' || typeof history.pushState !== 'function') return
  const push = history.pushState.bind(history)
  const replace = history.replaceState.bind(history)
  history.pushState = function (...args: Parameters<History['pushState']>) {
    push(...args)
    const key = entryKey()
    if (!key) return
    cursor = Math.max(cursor, -1) + 1
    trail.splice(cursor, trail.length, key)
  } as History['pushState']
  history.replaceState = function (...args: Parameters<History['replaceState']>) {
    replace(...args)
    const key = entryKey()
    if (!key) return
    if (cursor < 0) {
      trail.push(key)
      cursor = 0
      return
    }
    trail[cursor] = key
  } as History['replaceState']
}

record()

/**
 * Whether this arrival is a step through the tab's own history, not a new push.
 *
 * `performance.navigation.type` describes the document, not the SPA: it says `navigate` for
 * every route change inside one tab, so a screen asking it never learns that the reader went
 * Back. An arrival at an entry this document has already stood on — and is not standing on
 * now — is exactly that Back or Forward, and it is the only fact the app needs: a place
 * belongs to the entry the reader returns to, not to the one they pushed over it.
 */
export function isHistoryTravel(): boolean {
  const key = entryKey()
  if (!key) return false
  const at = trail.indexOf(key)
  if (at === -1) {
    // An entry written before this document existed: the page the reader loaded.
    trail.push(key)
    cursor = trail.length - 1
    return false
  }
  if (at === cursor) return false
  cursor = at
  return true
}

/**
 * Coming back to a screen the reader left: a reload, or the Back they asked for.
 *
 * A citation is a place in another document, and the way back is Back — both the browser's
 * own Back and the «Назад» inside a document. A screen that only listened to `reload`
 * dropped the reader at the top of the answer they were checking (465 pixels to 0), so this
 * is the question a screen asks before it chooses between "restore the place" and "show the
 * latest turn".
 */
export function returnsToPlace(navigationType: string | undefined): boolean {
  if (navigationType === 'reload' || navigationType === 'back_forward') return true
  return isHistoryTravel()
}

export function currentNavigationType(): string | undefined {
  if (typeof performance === 'undefined') return undefined
  return (performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined)
    ?.type
}

/** Remember the place under this dialogue's name, for this tab only. */
export function rememberPlace(store: PlaceStore, place: Place): void {
  try {
    store.setItem(PLACE_KEY, JSON.stringify(stamp(place)))
  } catch {
    // A full or blocked storage is not a reason to break the page it is leaving.
  }
}

/**
 * Look at the place without spending it.
 *
 * The judgement "is this a return?" can only be made at the first frame: the router writes
 * the entry's state a tick after the route renders. A screen that spent the place while
 * asking the question lost it in the tick between the question and the answer.
 */
export function peekPlace(store: PlaceStore, sessionId: string): number | null {
  try {
    const raw = store.getItem(PLACE_KEY)
    if (!raw) return null
    const place = JSON.parse(raw) as Partial<Stamped<Place>>
    if (place.sessionId !== sessionId || !fresh(place.at)) return null
    const y = typeof place.y === 'number' && Number.isFinite(place.y) ? place.y : 0
    return y > 0 ? y : null
  } catch {
    return null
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
    const place = JSON.parse(raw) as Partial<Stamped<Place>>
    if (place.sessionId !== sessionId || !fresh(place.at)) return null
    const y = typeof place.y === 'number' && Number.isFinite(place.y) ? place.y : 0
    return y > 0 ? y : null
  } catch {
    return null
  }
}

/** Remember where a document was being read (window scroll and optional split-pane scroll). */
export function rememberDocumentPlace(store: PlaceStore, place: DocumentPlace): void {
  try {
    store.setItem(DOC_PLACE_KEY, JSON.stringify(stamp(place)))
  } catch {
    // A full or blocked storage is not a reason to break the page it is leaving.
  }
}

/** Look at a document's place without spending it; see `peekPlace`. */
export function peekDocumentPlace(
  store: PlaceStore,
  documentId: string,
): { y: number; paneY?: number } | null {
  try {
    const raw = store.getItem(DOC_PLACE_KEY)
    if (!raw) return null
    const place = JSON.parse(raw) as Partial<Stamped<DocumentPlace>>
    if (place.documentId !== documentId || !fresh(place.at)) return null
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

/** Take a document's reading position back once, for the reload of that document. */
export function takeDocumentPlace(
  store: PlaceStore,
  documentId: string,
): { y: number; paneY?: number } | null {
  try {
    const raw = store.getItem(DOC_PLACE_KEY)
    if (!raw) return null
    store.removeItem(DOC_PLACE_KEY)
    const place = JSON.parse(raw) as Partial<Stamped<DocumentPlace>>
    if (place.documentId !== documentId || !fresh(place.at)) return null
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

/**
 * Keep the place of a screen that is about to lose the window.
 *
 * `pagehide` is a closed tab or a reload, but a citation opens a document by routing to it,
 * and no page-hide fires while the window stays on the same document. So a screen also
 * writes its place on the way out of the route, and the one that comes back reads it. The
 * two writers share one key per screen: the last place is the place to return to.
 */
export function keepPlace(store: PlaceStore, place: Place): void {
  rememberPlace(store, place)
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
