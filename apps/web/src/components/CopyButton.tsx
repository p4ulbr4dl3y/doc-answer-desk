import type { Ref } from 'react'

import { useCopy } from '@/hooks/useCopy'

import { Icon } from './icons'

/**
 * One copy, one feedback, wherever it is used. The label says what was copied, because
 * "Скопировано" over an answer and over a quote mean different things. A refused copy
 * keeps its red words: a sign alone must not hide the fact that nothing was copied.
 */
export function CopyButton({
  text,
  idle,
  done,
  failed = 'Не удалось скопировать',
  shortcut,
  buttonRef,
  resetKey,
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
  /** The subject of the copy; changing it forgets the previous tick without moving focus. */
  resetKey?: string
}) {
  const { state, copy } = useCopy(resetKey ?? text)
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
        className={`flex shrink-0 items-center justify-center rounded-control transition-colors can-hover:bg-rule/60 can-hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink ${
          state === 'failed'
            ? 'h-11 gap-1 px-2 text-caption font-medium text-rust md:h-8'
            : 'size-11 text-ink-faint md:size-8'
        }`}
      >
        {state === 'failed' ? (
          'Не скопировалось'
        ) : (
          <Icon
            name={state === 'copied' ? 'check' : 'copy'}
            className={state === 'copied' ? 'size-4 text-jade' : 'size-4'}
          />
        )}
      </button>
      {/* A copy that did not happen must say so to a reader who cannot see the icon. */}
      {state !== 'idle' ? (
        <span role="status" className="sr-only">
          {state === 'failed' ? `${failed}. Выделите текст вручную.` : `${done}.`}
        </span>
      ) : null}
    </>
  )
}
