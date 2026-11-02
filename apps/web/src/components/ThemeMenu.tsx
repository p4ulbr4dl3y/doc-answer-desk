import { useSyncExternalStore, useRef, useState } from 'react'

import {
  THEME_LABELS,
  resolveTheme,
  setTheme,
  subscribe,
  systemIsDark,
  themePreference,
} from '@/lib/theme'
import type { Theme } from '@/lib/theme'

function IconSun() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      className="size-4"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="4.2" />
      <path d="M12 2.6v2M12 19.4v2M2.6 12h2M19.4 12h2M5.4 5.4l1.4 1.4M17.2 17.2l1.4 1.4M18.6 5.4l-1.4 1.4M6.8 17.2l-1.4 1.4" />
    </svg>
  )
}

function IconMoon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinejoin="round"
      className="size-4"
      aria-hidden="true"
    >
      <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z" />
    </svg>
  )
}

/**
 * The room's only switch.
 *
 * A theme is a once-a-month decision, so it gets one glyph and no label: the glyph shows
 * what the screen is now (a sun in daylight, a moon at night), the tooltip and the menu say
 * what was chosen, and `Как в системе` keeps following the operating system until the
 * reader overrules it. It sits in the masthead because it is a fact about the whole
 * application, not about the document on screen.
 */
export function ThemeMenu() {
  const pref = useSyncExternalStore(subscribe, themePreference, () => 'system' as Theme)
  const dark = useSyncExternalStore(subscribe, systemIsDark, () => false)
  const theme = resolveTheme(pref, dark)
  const [open, setOpen] = useState(false)
  const buttonRef = useRef<HTMLButtonElement>(null)

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  function choose(next: Theme) {
    setTheme(next)
    close()
  }

  return (
    <div className="relative">
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Тема: ${THEME_LABELS[pref].toLowerCase()}`}
        title={`Тема: ${THEME_LABELS[pref].toLowerCase()}`}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex size-8 items-center justify-center rounded-control text-ink-faint transition-colors duration-150 ease-out-quick can-hover:bg-rule/60 can-hover:text-ink"
      >
        {theme === 'dark' ? <IconMoon /> : <IconSun />}
      </button>
      {open ? (
        <>
          <div aria-hidden="true" className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div
            role="menu"
            aria-label="Тема"
            className="absolute right-0 top-full z-20 mt-1 w-max min-w-44 rounded-panel border border-rule-strong bg-sheet p-1 shadow-pop"
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                close()
                return
              }
              if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
              const items = [
                ...event.currentTarget.querySelectorAll<HTMLElement>('[role="menuitemradio"]'),
              ]
              if (items.length === 0) return
              event.preventDefault()
              const at = items.indexOf(document.activeElement as HTMLElement)
              const step = event.key === 'ArrowDown' ? 1 : -1
              const next =
                at === -1
                  ? step === 1
                    ? 0
                    : items.length - 1
                  : (at + step + items.length) % items.length
              items[next]?.focus()
            }}
          >
            {(Object.keys(THEME_LABELS) as Theme[]).map((option, index) => (
              <button
                key={option}
                type="button"
                role="menuitemradio"
                aria-checked={pref === option}
                autoFocus={pref === option || (pref === 'system' && index === 0)}
                onClick={() => choose(option)}
                className={`flex min-h-11 w-full items-center gap-2 whitespace-nowrap rounded-control px-2.5 py-2 text-left text-small transition-colors focus:outline-none md:min-h-0 ${
                  pref === option ? 'text-ink' : 'text-ink-soft'
                } can-hover:bg-paper focus-visible:bg-paper`}
              >
                {/* The choice is a tick, not a fill: three rows of equal weight read as a
                    list of options, and an empty column says "none of these" for free. */}
                <span aria-hidden="true" className="w-3 shrink-0 text-ink">
                  {pref === option ? '✓' : ''}
                </span>
                {THEME_LABELS[option]}
              </button>
            ))}
          </div>
        </>
      ) : null}
    </div>
  )
}
