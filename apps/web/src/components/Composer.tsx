import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { useDismiss } from '@/hooks/useDismiss'
import type { Panel } from '@/lib/popover'
import { AttachPanel, AttachedDocuments } from './attach'
import { leftOffsetOf, roomAt } from './composerPlacement'
import type { DocumentOption } from './DocumentPicker'
import { IconButton } from './ui'
type ComposerProps = {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
  pending: boolean
  onCancel?: () => void
  disabled?: boolean
  placeholder?: string
  autoFocus?: boolean
  /** The corpus the `@` picker offers; empty hides the picker unless `canAttach` is set. */
  documents?: readonly DocumentOption[]
  /** Documents the question is narrowed to; each one becomes a removable chip. */
  selected?: readonly DocumentOption[]
  onAddDocument?: (id: string) => void
  /** Allow opening the picker lazily before documents finish loading. */
  canAttach?: boolean
  onOpenPicker?: () => void
  /** The scope holds as many documents as the server accepts: attaching is over. */
  scopeFull?: boolean
  onRemoveDocument?: (id: string) => void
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
  canAttach = false,
  onOpenPicker,
  scopeFull = false,
  onRemoveDocument,
}: ComposerProps) {
  const blocked = pending || disabled || value.trim().length === 0
  // A phone that opens the keyboard before the reader has chosen a question hides the
  // corpus behind it; a device without a touch screen can take the focus immediately.
  const [focus] = useState(() => autoFocus && navigator.maxTouchPoints === 0)
  const [picker, setPicker] = useState(false)
  const [anchor, setAnchor] = useState({ picker: 0 })
  const [room, setRoom] = useState<{ picker: Panel }>({
    picker: { side: 'up', size: 0 },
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

  useEffect(() => {
    const measure = () => {
      const panel = roomAt(triggerRef.current)
      setRoom({ picker: panel })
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
    if (!value) {
      node.style.height = ''
      return
    }
    node.style.height = 'auto'
    node.style.height = `${node.scrollHeight}px`
  }, [value])

  // A popover over the question, not a panel that pushes it down: attaching a document
  // is a detour, and the words already typed must stay where the reader left them.
  useDismiss(!!picker, () => setPicker(false), [pickerRef, triggerRef])

  const offered = documents.filter((option) => !selected.some((doc) => doc.id === option.id))
  const attachAvailable = offered.length > 0 || canAttach

  function change(next: string) {
    onChange(next)
    const typing = attachAvailable && next.endsWith('@')
    // Every way in — the button and the trailing `@` — places the panel the same way.
    if (typing && !picker) {
      onOpenPicker?.()
      openPicker(triggerRef.current)
    }
    setPicker(typing)
  }

  function openPicker(node: HTMLButtonElement | null) {
    setAnchor({ picker: leftOffsetOf(node) })
    setRoom({ picker: roomAt(node) })
  }

  function pick(id: string) {
    onAddDocument?.(id)
    setPicker(false)
    onChange(value.replace(/@\s*$/, ''))
    inputRef.current?.focus()
  }

  function send() {
    if (blocked) return
    setPicker(false)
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
      if (event.nativeEvent.isComposing || event.keyCode === 229) return
      send()
    }
  }

  return (
    // The composer is the one surface that lifts off the paper: it is where the reader
    // acts, and it stays legible while the keyboard is open.
    <form
      className="relative rounded-panel border border-rule-strong bg-sheet shadow-sheet transition-colors duration-150 ease-out-quick has-[textarea:focus]:border-ink"
      onSubmit={(event) => {
        event.preventDefault()
        send()
      }}
    >
      <AttachedDocuments selected={selected} onRemove={onRemoveDocument} />
      {/* On a phone the picker opens inside the composer, where the keyboard leaves no
          room for a floating panel; on a wide screen it is a popover above the field. The
          floating starts at `lg`, where the composer has a column of its own — below that
          the layout is one column and a floating panel would fall on the section under the
          composer (ADR-0111). */}
      <AttachPanel
        open={picker}
        panelRef={pickerRef}
        options={offered}
        attached={selected}
        onPick={pick}
        onClose={() => {
          setPicker(false)
          triggerRef.current?.focus()
        }}
        anchor={anchor.picker}
        room={room.picker}
      />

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
        /* Enter sends: a phone's return key should say so, and a question starts with a
           capital letter. Shift+Enter still breaks the line where a keyboard has one. */
        enterKeyHint="send"
        autoCapitalize="sentences"
        className="block max-h-[40dvh] w-full resize-none overflow-y-auto bg-transparent px-3.5 pb-1 pt-3 font-serif text-read text-ink outline-none placeholder:text-ink-faint disabled:text-ink-faint md:max-h-[240px]" // design-allow: R6 ADR-0038
      />

      <div className="flex items-center gap-1.5 px-2 pb-1.5 sm:gap-2">
        {/* The left block: attach button or the wait notice while answering. `mr-auto`
            pushes the action controls to the right. */}
        <div className="mr-auto flex min-h-9 min-w-0 items-center gap-1.5 sm:gap-2">
          {pending ? (
            <span className="px-1.5 text-caption leading-5 text-ink-faint">
              Следующий вопрос — после ответа.
            </span>
          ) : (
            <>
              {attachAvailable ? (
                <IconButton
                  size="md"
                  ref={triggerRef}
                  aria-expanded={picker}
                  icon="attach"
                  label="Прикрепить"
                  title="Прикрепить документ"
                  onClick={() => {
                    if (!picker) onOpenPicker?.()
                    openPicker(triggerRef.current)
                    setPicker((open) => !open)
                  }}
                />
              ) : null}

              {scopeFull ? (
                /* A button that would do nothing is a bug on screen; the sentence is the reason. */
                <span
                  title="Документов в вопросе уже максимум"
                  className="whitespace-normal break-words text-caption text-ink-faint"
                  data-scope-full
                >
                  Максимум документов
                </span>
              ) : null}
            </>
          )}
        </div>

        {/* Both controls stay mounted, and only `hidden` moves between them. React swaps a
            button for another inside that button's own click handler, and Chromium resolves
            the click's activation behaviour after the handler returns: the click on «Стоп»
            then lands on the submit `IconButton` that replaced it, submits the form and
            starts the very question it stopped. Two stable nodes keep the clicked button in
            place, so stopping stays stopping. */}
        <IconButton
          size="md"
          icon="stop"
          label={onCancel ? 'Стоп' : 'Отвечаю…'}
          title={onCancel ? 'Остановить ответ' : 'Отвечаю на вопрос'}
          busy={!onCancel}
          onClick={onCancel}
          hidden={!pending}
        />
        <IconButton
          size="md"
          type="submit"
          variant="primary"
          icon="send"
          label="Спросить"
          title="Спросить"
          disabled={blocked}
          hidden={pending}
        />
      </div>
    </form>
  )
}
