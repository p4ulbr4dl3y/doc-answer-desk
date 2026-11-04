import type { ReactNode } from 'react'

/**
 * A key, not a box: the frame belongs to the control the hint sits in, so a bordered keycap
 * inside a bordered button was a third hairline in a 32px object. Mono and faint is enough
 * to read as a key, and it stops shouting from the masthead.
 */
export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="font-mono text-micro leading-4 text-ink-faint">{children}</kbd>
}
