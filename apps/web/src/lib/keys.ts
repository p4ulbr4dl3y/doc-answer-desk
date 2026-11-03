/** A key pressed inside a field belongs to that field, not to the reader. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  return ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)
}

/**
 * The modifier a person actually presses. The palette answers to both `Ctrl` and `⌘`; a hint
 * that only ever says `Ctrl` on a Mac names the foreign key for half the readers.
 */
export function modKey(): string {
  const ua = globalThis.navigator?.userAgent ?? ''
  return /mac|iphone|ipad|ipod/i.test(ua) ? '⌘' : 'Ctrl'
}

/** The chord as a reader writes it: `⌘K` on Apple hardware, `Ctrl+K` everywhere else. */
export function chord(key: string): string {
  const mod = modKey()
  return mod === '⌘' ? `${mod}${key}` : `${mod}+${key}`
}
