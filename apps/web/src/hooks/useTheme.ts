import { useSyncExternalStore } from 'react'

import {
  resolveTheme,
  resolveTone,
  scanToneChoice,
  subscribe,
  systemIsDark,
  themePreference,
} from '@/lib/theme'
import type { ResolvedTheme, ScanTone, Theme } from '@/lib/theme'

/**
 * React's view of the room. The store in `lib/theme.ts` owns the decision; this only
 * subscribes to it, so a preference changed in the masthead, in the palette or by the
 * operating system at sunset reaches every screen without a reload.
 */
export function useThemeState(): {
  pref: Theme
  theme: ResolvedTheme
  /** What the scan is lit by right now. */
  tone: ScanTone
  /** What the reader pinned, or null while the lamp follows the room. */
  pinned: ScanTone | null
} {
  const pref = useSyncExternalStore(subscribe, themePreference, () => 'system' as Theme)
  const dark = useSyncExternalStore(subscribe, systemIsDark, () => false)
  const pinned = useSyncExternalStore(subscribe, scanToneChoice, () => null as ScanTone | null)
  const theme = resolveTheme(pref, dark)
  return { pref, theme, tone: resolveTone(pinned, theme), pinned }
}
