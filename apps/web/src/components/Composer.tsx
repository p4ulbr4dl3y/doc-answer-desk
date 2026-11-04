import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'

import { useDismiss } from '@/hooks/useDismiss'
import type { Panel, PanelSide } from '@/lib/popover'
import { anchorOffset, coverOwnCard, roomAround, stickyTopInset } from '@/lib/popover'

import { DocumentPicker } from './DocumentPicker'
import type { DocumentOption } from './DocumentPicker'
import { Button } from './ui'

/**
 * The distance from the composer's right edge to the trigger, so a popover lines up with the
 * control that opened it rather than with the edge of the card.
 */
function offsetOf(node: HTMLButtonElement | null): number {
  const form = node?.closest('form')
  return anchorOffset(node, form ?? null)
}

/** Which way a popover leaves the composer, and how much room it has there. */
function roomAt(node: Element | null): Panel {
  const box = node?.closest('form')?.getBoundingClientRect()
  if (!box) return roomAround(null)
  // A chooser that cannot fit beside a tall card takes the card's place instead of half
  // leaving the window; and the sticky masthead is not room, it is chrome.
  const inset = stickyTopInset()
  return coverOwnCard(box, roomAround(box, undefined, inset), undefined, inset)
}

/**
 * Where a panel sits relative to the card: above it, below it, or in its place. `over`
 * follows the card's own bottom edge, so the panel grows upwards over the composer.
 */
const PANEL_PLACE: Record<PanelSide, string> = {
  up: 'md:bottom-full md:mb-2',
  down: 'md:top-full md:mt-2',
  over: 'md:bottom-0',
}

type ComposerProps = {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  pending: boolean
  onCancel?: () => void
  disabled?: boolean
  placeholder?: string
  autoFocus?: boolean
  /** The corpus the `@` picker offers; empty hides the picker. */
  documents?: readonly DocumentOption[]
  /** Documents the question is narrowed to; each one becomes a removable chip. */
  selected?: readonly DocumentOption[]
  onAddDocument?: (id: string) => void
  onRemoveDocument?: (id: string) => void
  /** Extra request controls, rendered inside the settings popover. */
  settings?: ReactNode
}

/**
 * Enter sends, Shift+Enter breaks the line: a question is usually one paragraph, and a
 * textarea that only sends on click makes a keyboard-only dialogue tedious.
 *
 * A trailing `@` opens the document picker, the way a person starts naming a document
 * mid-sentence. The marker is removed when a document is chosen, so the question keeps
 * only the words that were meant for the answerer.
 */
export function Composer({
  value,
  onChange,
  onSubmit,
  pending,
  onCancel,
  disabled = false,
  placeholder = 'Что найти в документах?',
  autoFocus = false,
  documents = [],
  selected = [],
  onAddDocument,
  onRemoveDocument,
  settings,
}: ComposerProps) {
  const blocked = pending || disabled || value.trim().length === 0
  // A phone that opens the keyboard before the reader has chosen a question hides the
  // corpus behind it; a device without a touch screen can take the focus immediately.
  const [focus] = useState(() => autoFocus && navigator.maxTouchPoints === 0)
  const [picker, setPicker] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  // A popover belongs to its trigger, not to the edge of the form. The offset is measured
  // when it opens, because the trigger's distance from the right edge depends on how many
  // controls the row holds.
  const [anchor, setAnchor] = useState({ picker: 0, settings: 0 })
  // Which way a popover opens, and how tall it may be there. A panel that always opened
  // upwards left the screen on the home screen, where the composer sits high and the room
  // is below it; in a chat the composer sits at the bottom and the room is above. The side
  // is measured, not chosen by screen: whatever space the trigger has, the panel uses it.
  const [room, setRoom] = useState<{ picker: Panel; settings: Panel }>({
    picker: { side: 'up', size: 0 },
    settings: { side: 'up', size: 0 },
  })
  const pickerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // While an answer runs the field is disabled, and the browser moves focus out of a
  // disabled control to the body. When the turn ends the reader is ready for the next
  // question: give the field its focus back without moving the page under them.
  const wasPending = useRef(pending)
  useEffect(() => {
    if (wasPending.current && !pending && !disabled) {
      inputRef.current?.focus({ preventScroll: true })
    }
    wasPending.current = pending
  }, [pending, disabled])
  const [panelSide, setPanelSide] = useState<'up' | 'down' | null>(null)
  const settingsRef = useRef<HTMLDivElement>(null)
  const settingsTriggerRef = useRef<HTMLButtonElement>(null)

  // The arrow on the settings trigger has to know its side before the panel is opened: a
  // chevron pointing up over a panel that drops down is worse than no chevron at all.
  // Measured once after paint, and again whenever the window changes size.
  useEffect(() => {
    const measure = () => {
      const panel = roomAt(settingsTriggerRef.current ?? triggerRef.current)
      setRoom({ picker: panel, settings: panel })
      // The forecast is fresh again; the last measured side is what it replaces.
      setPanelSide(null)
    }
    const frame = requestAnimationFrame(measure)
    window.addEventListener('resize', measure)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', measure)
    }
  }, [])

  // The field grows with the question instead of offering a drag handle: on a phone the
  // handle is unusable, and on a desktop it is the only piece of native chrome on screen.
  // The cap lives in CSS (`max-h`), so a phone with the keyboard open does not lose half
  // the screen to a long question.
  useLayoutEffect(() => {
    const node = inputRef.current
    if (!node) return
    node.style.height = 'auto'
    node.style.height = `${node.scrollHeight}px`
  }, [value])

  // Where the panel actually stands, once it stands: the trigger and the panel are both in
  // hand here, so the arrow is corrected rather than trusted.
  useLayoutEffect(() => {
    if (!settingsOpen) return
    const panel = settingsRef.current?.getBoundingClientRect()
    const trigger = settingsTriggerRef.current?.getBoundingClientRect()
    if (!panel || !trigger) return
    setPanelSide(panel.top + panel.height / 2 < trigger.top + trigger.height / 2 ? 'up' : 'down')
  }, [settingsOpen])

  // A popover over the question, not a panel that pushes it down: attaching a document
  // is a detour, and the words already typed must stay where the reader left them.
  useDismiss(!!picker, () => setPicker(false), [pickerRef, triggerRef])
  useDismiss(settingsOpen, () => setSettingsOpen(false), [settingsRef, settingsTriggerRef])

  useEffect(() => {
    if (!settingsOpen) return
    function onKeyDown(event: globalThis.KeyboardEvent) {
      // An open Select owns Escape first; only then does the panel close.
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setSettingsOpen(false)
      settingsTriggerRef.current?.focus()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [settingsOpen])

  const offered = documents.filter((option) => !selected.some((doc) => doc.id === option.id))

  // The settings arrow points at the panel and stays there. It used to turn the other way
  // once the panel was open — as a "way back" — and on a wide screen that left an arrow
  // pointing up over a panel that had dropped down: one glyph doing two jobs, and the open
  // state doing them wrong. The side is measured from the panel itself while it is open,
  // and remembered, because the forecast is only a forecast.
  const settingsUp = panelSide ? panelSide === 'up' : room.settings.side !== 'down'

  function change(next: string) {
    onChange(next)
    const typing = offered.length > 0 && next.endsWith('@')
    // Every way in — the button and the trailing `@` — places the panel the same way.
    if (typing && !picker) openPicker(triggerRef.current)
    setPicker(typing)
  }

  function openPicker(node: HTMLButtonElement | null) {
    setAnchor((prev) => ({ ...prev, picker: offsetOf(node) }))
    setRoom((prev) => ({ ...prev, picker: roomAt(node) }))
  }

  function pick(id: string) {
    onAddDocument?.(id)
    setPicker(false)
    onChange(value.replace(/@\s*$/, ''))
    inputRef.current?.focus()
  }

  function send() {
    if (blocked) return
    // The request leaves with the settings it was sent with; a popover left open would
    // describe a request that is already on its way.
    setPicker(false)
    setSettingsOpen(false)
    onSubmit()
  }

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Escape' && picker) {
      event.preventDefault()
      setPicker(false)
      return
    }
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      send()
    }
  }

  return (
    // The composer is the one surface that lifts off the paper: it is where the reader
    // acts, and it stays legible while the keyboard is open.
    <form
      className="relative rounded-panel border border-rule-strong bg-sheet shadow-sheet transition-colors duration-150 ease-out-quick focus-within:border-ink"
      onSubmit={(event) => {
        event.preventDefault()
        send()
      }}
    >
      {selected.length > 0 ? (
        <ul aria-label="Вопрос по документам" className="flex flex-wrap gap-1 px-2 pt-2">
          {selected.map((doc) => (
            // A chip is one long document title wide unless it is allowed to shrink: a flex
            // item's automatic minimum is its content, so `truncate` inside never had a
            // width to truncate to and the chip hung past the composer's edge.
            <li key={doc.id} className="min-w-0">
              <span className="inline-flex min-h-11 max-w-full min-w-0 items-center gap-1 rounded-control border border-rule bg-paper pl-2 pr-0.5 text-caption text-ink-soft md:min-h-9">
                {/* The full title stays reachable where the chip cuts it, and the remove
                    button already names it for a screen reader. */}
                <span className="truncate" title={doc.name}>
                  {doc.name}
                </span>
                <button
                  type="button"
                  onClick={() => onRemoveDocument?.(doc.id)}
                  aria-label={`Убрать ${doc.name}`}
                  // A 32px glyph, a 44px target on touch.
                  className="relative flex size-8 shrink-0 items-center justify-center rounded-control text-read leading-none text-ink-faint transition-colors after:absolute after:-inset-1.5 after:content-[''] can-hover:bg-rule can-hover:text-ink md:after:hidden"
                >
                  ×
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {/* On a phone the picker opens inside the composer, where the keyboard leaves no
          room for a floating panel; on a wide screen it is a popover above the field. */}
      {picker ? (
        <div
          ref={pickerRef}
          style={{ right: anchor.picker, maxHeight: room.picker.size || undefined }}
          className={`flex min-h-0 flex-col border-b border-rule p-2 md:absolute md:w-80 md:border-0 md:p-0 ${PANEL_PLACE[room.picker.side]}`}
        >
          <DocumentPicker
            options={offered}
            attached={selected}
            // The composer sits on a corpus it only partly holds: the index is asked once
            // the loaded rows stop answering.
            searchable
            onPick={pick}
            onClose={() => {
              setPicker(false)
              triggerRef.current?.focus()
            }}
            className="flex min-h-0 flex-col md:rounded-panel md:border md:border-rule-strong md:bg-sheet md:p-3 md:shadow-pop"
          />
        </div>
      ) : null}

      {/* The field keeps its place and its height while the answer runs: a panel that grows
          and shrinks with the turn moves the one control the reader is aiming at. What it
          loses is the invitation — the placeholder — because a question typed here could not
          be sent until the turn ends. */}
      <textarea
        ref={inputRef}
        value={value}
        onChange={(event) => change(event.target.value)}
        onKeyDown={keyDown}
        placeholder={pending ? '' : placeholder}
        autoFocus={focus && !pending}
        rows={2}
        disabled={disabled || pending}
        aria-label="Вопрос"
        className="block max-h-[40dvh] w-full resize-none overflow-y-auto bg-transparent px-3.5 pb-1 pt-3 font-serif text-read text-ink outline-none placeholder:text-ink-faint disabled:text-ink-faint md:max-h-[240px]"
      />

      {/* On a phone the panel is part of the composer, not a popover: it sits above the
          action row, so the send button keeps the card's bottom edge instead of floating
          in the middle of an open panel. */}
      {settings && settingsOpen ? (
        <div
          ref={settingsRef}
          style={{ right: anchor.settings, maxHeight: room.settings.size || undefined }}
          className={`overflow-y-auto border-t border-rule px-3 py-3 md:absolute md:z-20 md:w-72 md:rounded-panel md:border md:border-rule-strong md:bg-sheet md:p-3 md:shadow-pop ${PANEL_PLACE[room.settings.side]}`}
        >
          {settings}
        </div>
      ) : null}

      <div className="flex items-center gap-2 px-2 pb-1.5">
        {/* The left side keeps the row's growth, so the action stays on the right edge.
            `min-h-9` holds the row's height either way: the buttons are 36px, and the one
            sentence the wait needs is shorter than that but must not shorten the panel.
            The wait itself is described by `LiveSteps`, above the answer: a second clock
            in the composer counted the same seconds and read as a second process. */}
        <div className="mr-auto flex min-h-9 min-w-0 flex-wrap items-center gap-2">
          {pending ? (
            <span className="px-1.5 text-caption leading-5 text-ink-faint">
              Следующий вопрос — после ответа.
            </span>
          ) : null}
        </div>

        {offered.length > 0 && !pending ? (
          <Button
            variant="ghost"
            size="md"
            ref={triggerRef}
            aria-expanded={picker}
            /* The name is the words on the button: a voice user who says what they see
               has to be understood, so the visible «Прикрепить» is the name and the
               tooltip is the sentence that completes it. */
            aria-label="Прикрепить"
            title="Прикрепить документ"
            onClick={() => {
              setSettingsOpen(false)
              openPicker(triggerRef.current)
              setPicker((open) => !open)
            }}
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              className="size-4"
              aria-hidden="true"
            >
              <path
                d="M8 12.5l6.2-6.2a2.5 2.5 0 0 1 3.5 3.5l-7.4 7.4a4 4 0 0 1-5.7-5.7l7.1-7.1"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            {/* A 320px phone cannot hold three labels in the row: the icon stands in,
                and `aria-label` above keeps the name. */}
            <span className="hidden min-[390px]:inline">Прикрепить</span>
          </Button>
        ) : null}

        {settings && !pending ? (
          <button
            type="button"
            ref={settingsTriggerRef}
            aria-expanded={settingsOpen}
            onClick={() => {
              setPicker(false)
              setAnchor((prev) => ({ ...prev, settings: offsetOf(settingsTriggerRef.current) }))
              setRoom((prev) => ({ ...prev, settings: roomAt(settingsTriggerRef.current) }))
              setSettingsOpen((open) => !open)
            }}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-control px-2 text-small font-medium text-ink-soft transition-colors can-hover:bg-rule/50 can-hover:text-ink md:min-h-9"
          >
            Настройки
            <svg
              viewBox="0 0 12 8"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              // On a phone the panel is part of the card and always sits above this row, so
              // the arrow points up there. On a wide screen the edge is measured, and the
              // arrow follows the side the panel was found on: an arrow pointing up over a
              // panel that dropped down is worse than none.
              className={`size-3 rotate-180 transition-transform duration-150 ease-out-quick ${
                settingsUp ? 'md:rotate-180' : 'md:rotate-0'
              }`}
            >
              <path d="M1 1.5 6 6.5l5-5" />
            </svg>
          </button>
        ) : null}

        {pending ? (
          <Button
            variant="ghost"
            onClick={onCancel}
            disabled={!onCancel}
            title={onCancel ? 'Остановить ответ' : undefined}
          >
            {onCancel ? 'Стоп' : 'Отвечаю…'}
          </Button>
        ) : (
          <Button type="submit" disabled={blocked}>
            Спросить
          </Button>
        )}
      </div>
    </form>
  )
}
