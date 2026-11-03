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

type PlaceStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

type Place = { sessionId: string; y: number }

/**
 * A reload is the same reading, a navigation is a new one.
 *
 * Opening a dialogue from the list asks for its latest turn. Reloading the dialogue that is
 * already open asks for the paragraph the reader was in the middle of — and the browser does
 * not restore it here, because this page is a router that owns the window: what it restores
 * is the top.
 */
export function isReload(navigationType: string | undefined): boolean {
  return navigationType === 'reload'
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
