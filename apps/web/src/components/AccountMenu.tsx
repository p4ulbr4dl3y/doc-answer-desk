import { useRef, useState } from 'react'

import { useMe } from '@/api/queries'
import { signOut } from '@/lib/account'
import { setTheme } from '@/lib/theme'
import { useThemeState } from '@/lib/useTheme'

import { AccountPanel } from './AccountPanel'

function IconKey() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="size-4"
      aria-hidden="true"
    >
      <circle cx="8" cy="12" r="3.5" />
      <path d="M11.5 12H21M18 12v3M14.5 12v2.5" />
    </svg>
  )
}

/**
 * The desktop entrance to the global menu: one glyph in the masthead, the same panel the
 * phone opens from its own navigation. A key, not a person, because the product knows a
 * bearer key and its scopes and nothing else about the reader.
 */
export function AccountMenu() {
  const me = useMe()
  const { pref } = useThemeState()
  const [open, setOpen] = useState(false)
  const buttonRef = useRef<HTMLButtonElement>(null)

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  return (
    <div className="relative">
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Ключ и оформление"
        title="Ключ и оформление"
        onClick={() => setOpen((value) => !value)}
        className="inline-flex size-8 items-center justify-center rounded-control text-ink-faint transition-colors duration-150 ease-out-quick can-hover:bg-rule/60 can-hover:text-ink"
      >
        <IconKey />
      </button>
      {open ? (
        <>
          <div aria-hidden="true" className="fixed inset-0 z-10" onClick={close} />
          <div className="absolute right-0 top-full z-20 mt-1 w-max min-w-52 max-w-[calc(100vw-1.5rem)] rounded-panel border border-rule-strong bg-sheet py-1 shadow-pop">
            <AccountPanel
              me={me.data}
              pref={pref}
              onTheme={setTheme}
              onSignOut={signOut}
              onClose={close}
            />
          </div>
        </>
      ) : null}
    </div>
  )
}

/**
 * The phone entrance: the fifth tab. Not a route, a sheet - the bottom bar is the only
 * global chrome a phone has, and settings are what a bar's last tab is for. Without it a
 * phone could neither change the room nor leave the session at all.
 */
export function AccountTab() {
  const me = useMe()
  const { pref } = useThemeState()
  const [open, setOpen] = useState(false)
  const buttonRef = useRef<HTMLButtonElement>(null)

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  return (
    <>
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
        className="flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5 text-caption font-medium text-ink-faint transition-colors duration-150 ease-out-quick can-hover:text-ink"
      >
        <svg viewBox="0 0 24 24" fill="currentColor" className="size-5" aria-hidden="true">
          <circle cx="5" cy="12" r="1.7" />
          <circle cx="12" cy="12" r="1.7" />
          <circle cx="19" cy="12" r="1.7" />
        </svg>
        Ещё
      </button>
      {open ? (
        <div className="fixed inset-0 z-50 flex flex-col justify-end">
          <div aria-hidden="true" className="flex-1 bg-ink/25" onClick={close} />
          {/* A sheet, and square like every other surface: the design has no rounded
              corners, and a sheet that invented them would read as another product. */}
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Ключ и оформление"
            className="max-h-[80dvh] overflow-y-auto border-t border-rule-strong bg-sheet pb-[max(0.5rem,env(safe-area-inset-bottom))] shadow-pop"
          >
            <AccountPanel
              me={me.data}
              pref={pref}
              onTheme={setTheme}
              onSignOut={signOut}
              onClose={close}
            />
          </div>
        </div>
      ) : null}
    </>
  )
}
