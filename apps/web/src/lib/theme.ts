/**
 * The room, and the lamp in it.
 *
 * Two preferences decide how bright this product is. `theme` recolours the chrome - the
 * desk, the sheet, the lines, the ink. `scanTone` decides what happens to a scanned page,
 * which is evidence and therefore never recoloured: the strongest thing offered is a lamp,
 * a dimmer page under warmer light, and that only when the reader asks for it or when the
 * room is already dark.
 *
 * Everything here is a plain store rather than React state: the choice is read once, before
 * the first paint (`index.html` does the same thing in a dozen lines), then written to the
 * document element and to `localStorage`. React only subscribes to it.
 */

/** What the reader chose. `system` keeps following the operating system. */
export type Theme = 'light' | 'dark' | 'system'
/** What the screen actually is. */
export type ResolvedTheme = 'light' | 'dark'
/** How a scanned page is lit. There is no negative: a document is not a photograph. */
export type ScanTone = 'paper' | 'lamp'

export const THEME_KEY = 'ocrrag.theme'
export const SCAN_TONE_KEY = 'ocrrag.scan'

/** The colours the browser paints its own chrome with, kept in step with the theme. */
const THEME_COLOUR: Record<ResolvedTheme, string> = {
  // The browser paints its own chrome, so it needs the value, not the variable.
  light: '#e9eae3', // design-allow: R10 ADR-0038
  dark: '#14150e', // design-allow: R10 ADR-0038
}

export const THEME_LABELS: Record<Theme, string> = {
  light: 'Светлая',
  dark: 'Тёмная',
  system: 'Как в системе',
}

export const TONE_LABELS: Record<ScanTone, string> = {
  paper: 'Бумага',
  lamp: 'Лампа',
}

function darkQuery(): MediaQueryList | null {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return null
  return window.matchMedia('(prefers-color-scheme: dark)')
}

export function systemIsDark(): boolean {
  return darkQuery()?.matches ?? false
}

/**
 * A stored value is a fact, so junk is not a theme: an empty string, a typo from an older
 * build or a hand-edited key falls back to the default instead of blanking the screen.
 */
export function parseTheme(value: string | null | undefined): Theme {
  return value === 'light' || value === 'dark' || value === 'system' ? value : 'system'
}

export function parseTone(value: string | null | undefined): ScanTone | null {
  return value === 'paper' || value === 'lamp' ? value : null
}

export function resolveTheme(pref: Theme, systemDark: boolean): ResolvedTheme {
  if (pref === 'system') return systemDark ? 'dark' : 'light'
  return pref
}

/** Until the reader reaches for the lamp, it follows the room. */
export function defaultTone(theme: ResolvedTheme): ScanTone {
  return theme === 'dark' ? 'lamp' : 'paper'
}

/** A hand on the switch wins over the hour. */
export function resolveTone(choice: ScanTone | null, theme: ResolvedTheme): ScanTone {
  return choice ?? defaultTone(theme)
}

function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    // Private browsing and locked-down kiosks throw on access, not on write only.
    return null
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) window.localStorage.removeItem(key)
    else window.localStorage.setItem(key, value)
  } catch {
    // A refused preference is not a broken screen: the choice still holds for this tab.
  }
}

let preference: Theme = typeof window === 'undefined' ? 'system' : parseTheme(read(THEME_KEY))
let toneChoice: ScanTone | null =
  typeof window === 'undefined' ? null : parseTone(read(SCAN_TONE_KEY))
let resolved: ResolvedTheme = resolveTheme(preference, systemIsDark())

const listeners = new Set<() => void>()

function notify(): void {
  for (const listener of listeners) listener()
}

/**
 * Writes the decision where CSS and the browser chrome read it: one attribute for the
 * palette, one for the page, one for the scrollbars and form controls, one for the
 * address bar on a phone.
 */
export function apply(): void {
  resolved = resolveTheme(preference, systemIsDark())
  const tone = resolveTone(toneChoice, resolved)
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.dataset.theme = resolved
  root.dataset.scanTone = tone
  root.style.colorScheme = resolved
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (meta) meta.content = THEME_COLOUR[resolved]
}

export function themePreference(): Theme {
  return preference
}

export function scanToneChoice(): ScanTone | null {
  return toneChoice
}

export function resolvedTheme(): ResolvedTheme {
  return resolved
}

export function setTheme(pref: Theme): void {
  preference = pref
  write(THEME_KEY, pref)
  apply()
  notify()
}

/** `null` hands the lamp back to the room instead of pinning it. */
export function setScanTone(tone: ScanTone | null): void {
  toneChoice = tone
  write(SCAN_TONE_KEY, tone)
  apply()
  notify()
}

export function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

// A system that changes its mind at sunset is followed live, without a reload, and only
// while the reader has not overruled it.
darkQuery()?.addEventListener('change', () => {
  if (preference === 'system') apply()
  notify()
})

if (typeof document !== 'undefined') apply()
