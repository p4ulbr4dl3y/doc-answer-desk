import { useNavigate } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'

import { can, useMe } from '@/api/queries'
import { signOut } from '@/lib/account'
import { useDismiss } from '@/hooks/useDismiss'
import { setTheme } from '@/lib/theme'
import { useThemeState } from '@/hooks/useTheme'

import { AccountPanel } from './AccountPanel'
import { Sheet } from './Sheet'

/**
 * Three dots, because the menu's subject is "the rest": the room and the way out. A key
 * glyph named a thing that is no longer printed inside, a sun promised theme only while
 * hiding the exit behind it, a gear promises a settings world this product does not have,
 * and an avatar promises a profile that does not exist. Dots promise nothing they cannot
 * keep, and the phone's fifth tab can use the same mark for the same surface.
 */
function IconMore() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className="size-4" aria-hidden="true">
      <circle cx="5" cy="12" r="2" />
      <circle cx="12" cy="12" r="2" />
      <circle cx="19" cy="12" r="2" />
    </svg>
  )
}

/** The panel's exit: it waits for nothing — `signOut` reloads the document when it is done. */
function leave(): void {
  void signOut()
}

/**
 * The desktop entrance to the global menu: one glyph in the masthead, the same panel the
 * phone opens from its own navigation. The label says "Ещё" and not "настройки": there is
 * no settings page, and a name that overpromises makes the four rows inside feel broken.
 */
export function AccountMenu() {
  const me = useMe()
  const navigate = useNavigate()
  const { pref } = useThemeState()
  const [open, setOpen] = useState(false)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  useDismiss(open, () => setOpen(false), [panelRef, buttonRef])

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  function goAccess() {
    close()
    void navigate({ to: '/access' })
  }

  const goQuality = can(me.data, 'feedback:read')
    ? () => {
        close()
        void navigate({ to: '/quality' })
      }
    : undefined

  return (
    <div className="relative">
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Ещё"
        title="Ещё"
        onClick={() => setOpen((value) => !value)}
        className="inline-flex size-8 items-center justify-center rounded-control text-ink-faint transition-colors duration-150 ease-out-quick can-hover:bg-rule/60 can-hover:text-ink aria-expanded:bg-rule aria-expanded:text-ink"
      >
        <IconMore />
      </button>
      {open ? (
        <>
          <div
            ref={panelRef}
            className="absolute right-0 top-full z-30 mt-1 w-64 max-w-[calc(100vw-1.5rem)] rounded-panel border border-rule-strong bg-sheet py-1 shadow-pop"
          >
            <AccountPanel
              me={me.data}
              pref={pref}
              onTheme={setTheme}
              onSignOut={leave}
              onAccess={goAccess}
              onQuality={goQuality}
              onClose={close}
              closeOnTab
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
export function AccountTab({ active = false }: { active?: boolean }) {
  const me = useMe()
  const navigate = useNavigate()
  const { pref } = useThemeState()
  const [open, setOpen] = useState(false)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)

  // The sheet takes focus for itself on arrival, so the caret is moved into the rows one
  // frame later: the reader who opened this from the tab bar wants to walk it, not to tab
  // into it from the panel's own edge.
  useEffect(() => {
    if (!open) return
    const frame = requestAnimationFrame(() => {
      const current = panelRef.current?.querySelector<HTMLElement>('[aria-checked="true"]')
      ;(current ?? panelRef.current)?.focus()
    })
    return () => cancelAnimationFrame(frame)
  }, [open])

  function close() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  function goAccess() {
    close()
    void navigate({ to: '/access' })
  }

  const goQuality = can(me.data, 'feedback:read')
    ? () => {
        close()
        void navigate({ to: '/quality' })
      }
    : undefined

  return (
    <>
      <button
        type="button"
        ref={buttonRef}
        aria-haspopup="dialog"
        aria-expanded={open}
        // «Ещё» is a door, not a page, so it marks itself only when the page behind it is
        // one the sheet offers: «Доступ» or «Служба качества». The reader standing there
        // should not see a tab bar that says nobody is anywhere.
        aria-current={active ? 'page' : undefined}
        onClick={() => setOpen(true)}
        className={`flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5 text-caption font-medium transition-colors duration-150 ease-out-quick ${
          active ? 'tab-current-up text-ink' : 'text-ink-faint can-hover:text-ink'
        }`}
      >
        <span className="[&>svg]:size-5">
          <IconMore />
        </span>
        Ещё
      </button>
      {open ? (
        /* One sheet for the whole product: this surface used to carry its own scrim, its own
           height and its own Escape, so it was the one bottom sheet a thumb could not drag
           away and a keyboard could tab out of into the page behind. */
        <Sheet label="Оформление и доступ" onDismiss={close} place="over">
          <div
            ref={panelRef}
            tabIndex={-1}
            className="min-h-0 overflow-y-auto pb-[max(0.5rem,env(safe-area-inset-bottom))] outline-none" // design-allow: R6 ADR-0038
          >
            <AccountPanel
              me={me.data}
              pref={pref}
              onTheme={setTheme}
              onSignOut={leave}
              onAccess={goAccess}
              onQuality={goQuality}
              onClose={close}
            />
          </div>
        </Sheet>
      ) : null}
    </>
  )
}
