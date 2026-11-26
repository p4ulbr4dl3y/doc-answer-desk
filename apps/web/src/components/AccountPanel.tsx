import { useState } from 'react'

import type { MeResponse } from '@/api/types'
import { canManageAccess, canSignOut, describeKey } from '@/lib/account'
import { THEME_LABELS } from '@/lib/theme'
import type { Theme } from '@/lib/theme'

import { ConfirmInline } from './ConfirmInline'

type Props = {
  me: MeResponse | undefined
  pref: Theme
  onTheme: (theme: Theme) => void
  onSignOut: () => void
  onAccess: () => void
  /** The Service desk: a section, opened from here on a phone where the masthead is gone. */
  onQuality?: () => void
  onClose: () => void
  /** True in the popover: a menu that can be tabbed out of must not stay open. */
  closeOnTab?: boolean
}

/**
 * The only global menu in the product: who the key is, what the room looks like, and the way
 * out. Three things that belong to the whole application and to nothing on the screen, so
 * they share one surface instead of three stray controls in the chrome.
 *
 * It is a plain list of rows with no chrome of its own: the desktop popover and the phone
 * sheet are the same body in two containers, which is why they cannot drift apart.
 */
/** One row of the menu: the same box on the popover and inside the phone's sheet. */
const MENU_ROW =
  'flex min-h-11 w-full items-center gap-2 rounded-control px-4 py-2 text-left text-small text-ink-soft transition-colors can-hover:bg-marker-soft/60 can-hover:text-ink focus-visible:bg-marker-soft/60 focus-visible:text-ink focus-visible:outline-none md:min-h-0 md:px-2.5'

export function AccountPanel({
  me,
  pref,
  onTheme,
  onSignOut,
  onAccess,
  onQuality,
  onClose,
  closeOnTab = false,
}: Props) {
  const facts = describeKey(me)
  const [confirming, setConfirming] = useState(false)

  // The popover and the row menu close the same way: Escape goes back one step — the
  // question first, then the menu — and Tab leaves. A sheet keeps Tab inside itself, so
  // its panel is told not to close there; the keys are otherwise identical.
  function onKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.stopPropagation()
      if (confirming) setConfirming(false)
      else onClose()
      return
    }
    if (event.key === 'Tab' && closeOnTab) {
      event.preventDefault()
      onClose()
      return
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const rows = [
      ...event.currentTarget.querySelectorAll<HTMLElement>(
        '[role="menuitemradio"], [role="menuitem"]',
      ),
    ]
    if (rows.length === 0) return
    event.preventDefault()
    const at = rows.indexOf(document.activeElement as HTMLElement)
    const step = event.key === 'ArrowDown' ? 1 : -1
    const next =
      at === -1 ? (step === 1 ? 0 : rows.length - 1) : (at + step + rows.length) % rows.length
    rows[next]?.focus()
  }

  return (
    <div role="menu" aria-label="Оформление и доступ" onKeyDown={onKeyDown}>
      {/* Nothing here for a working key: the button that opened this menu is that fact. */}
      {facts ? (
        <div className="px-4 pb-1.5 pt-2 md:px-2.5">
          <p className="text-caption text-ink-faint">{facts}</p>
        </div>
      ) : null}

      {/*
        Access is administration, not a destination: it earns a row here rather than a fifth
        word in the masthead next to «Загрузка», where it would claim to be the same kind of
        thing (ADR-0042). A key without `keys:admin` does not see the row at all.
      */}
      {canManageAccess(me) ? (
        <>
          <button type="button" role="menuitem" onClick={onAccess} className={MENU_ROW}>
            {/* The same tick column the theme rows use, empty: one left edge for every word
                in the menu, so the rows read as one list and not two. */}
            <span aria-hidden="true" className="w-3 shrink-0" />
            Доступ
          </button>
          <div aria-hidden="true" className="my-1 border-t border-rule" />
        </>
      ) : null}

      {/* The desk is administration like the keys are: a row here, not a fifth word in the
          masthead or a sixth tab on a phone. A key without `feedback:read` never sees it. */}
      {onQuality ? (
        <>
          <button type="button" role="menuitem" onClick={onQuality} className={MENU_ROW}>
            <span aria-hidden="true" className="w-3 shrink-0" />
            Служба качества
          </button>
          <div aria-hidden="true" className="my-1 border-t border-rule" />
        </>
      ) : null}

      <p className="rule-label px-4 pb-1 pt-1 md:px-2.5">Тема</p>
      {(Object.keys(THEME_LABELS) as Theme[]).map((option) => (
        <button
          key={option}
          type="button"
          role="menuitemradio"
          aria-checked={pref === option}
          autoFocus={pref === option}
          onClick={() => onTheme(option)}
          className={MENU_ROW}
        >
          {/* The choice is a tick, not a fill: three rows of equal weight read as a list. */}
          <span aria-hidden="true" className="w-3 shrink-0 text-ink">
            {pref === option ? '✓' : ''}
          </span>
          {THEME_LABELS[option]}
        </button>
      ))}

      {canSignOut(me) ? (
        <>
          <div aria-hidden="true" className="my-1 border-t border-rule" />
          {confirming ? (
            /*
             * A second step with a different word. A key that took a phone call to find
             * must not disappear behind one mis-aimed tap, and the panel says what will
             * have to happen next instead of asking "вы уверены?".
             */
            <div className="px-4 py-1.5 md:px-2.5">
              <p className="pb-2 text-caption text-ink-soft">
                Ключ будет забыт. Войти снова можно только с ним.
              </p>
              <ConfirmInline
                cancelLabel="Остаться"
                actionLabel="Выйти"
                onCancel={() => setConfirming(false)}
                onConfirm={onSignOut}
              />
            </div>
          ) : (
            <button
              type="button"
              role="menuitem"
              onClick={() => setConfirming(true)}
              className={MENU_ROW}
            >
              <span aria-hidden="true" className="w-3 shrink-0" />
              Выйти из сессии
            </button>
          )}
        </>
      ) : null}
    </div>
  )
}
