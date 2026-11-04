import type { Ref } from 'react'

import { useCopy } from '@/hooks/useCopy'

/**
 * One copy, one feedback, wherever it is used.
 *
 * The answer copies itself, the source panel copies the passage behind it, and a reader
 * must not learn two different acts: the same tick, the same refusal, the same red word.
 * The label says what was copied, because "Скопировано" over an answer and over a quote
 * mean different things.
 */
export function CopyButton({
  text,
  idle,
  done,
  failed = 'Не удалось скопировать',
  shortcut,
  buttonRef,
}: {
  text: string
  /** What the button says before it is pressed. */
  idle: string
  /** What the status says once the text is in the clipboard. */
  done: string
  /** What the status says when the clipboard refused. */
  failed?: string
  /** The key that presses it, for a surface that listens for one on the panel itself. */
  shortcut?: string
  /** The element itself, so the panel's own key handler can press the same button. */
  buttonRef?: Ref<HTMLButtonElement>
}) {
  const { state, copy } = useCopy()

  const label = state === 'copied' ? done : state === 'failed' ? failed : idle

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => void copy(text)}
        aria-label={label}
        aria-keyshortcuts={shortcut}
        title={label}
        className={`relative flex shrink-0 items-center justify-center rounded-control transition-colors can-hover:bg-rule/60 can-hover:text-ink after:absolute after:-inset-2 after:content-[''] ${
          state === 'failed'
            ? 'h-8 gap-1 px-2 text-caption font-medium text-rust'
            : 'size-8 text-ink-faint'
        }`}
      >
        {state === 'failed' ? (
          'Не скопировалось'
        ) : state === 'copied' ? (
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-4 text-jade"
          >
            <path d="m5 12 4.5 4.5L19 7" />
          </svg>
        ) : (
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-4"
          >
            <rect x="9" y="9" width="11" height="11" rx="1.5" />
            <path d="M15 5.5A1.5 1.5 0 0 0 13.5 4h-8A1.5 1.5 0 0 0 4 5.5v8A1.5 1.5 0 0 0 5.5 15" />
          </svg>
        )}
      </button>
      {/* A copy that did not happen must say so to a reader who cannot see the icon. */}
      <span role="status" className="sr-only">
        {state === 'failed'
          ? `${failed}. Выделите текст вручную.`
          : state === 'copied'
            ? `${done}.`
            : ''}
      </span>
    </>
  )
}
