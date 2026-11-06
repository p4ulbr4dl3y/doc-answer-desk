import { useState } from 'react'

import { useChromeInset } from '@/hooks/useChromeInset'

import type { QuestionItem } from './QuestionIndex'
import { QuestionIndex } from './QuestionIndex'
import { Sheet } from './Sheet'
import { HOVER_STEP } from './button'
import { CloseButton } from './ui'

/**
 * The dialogue's map on a phone, where there is no margin to put it in.
 *
 * A strip under the title carries the dialogue's name once the title itself has scrolled
 * away, and the count of what the map holds. Fifteen questions in a 6000-pixel column are
 * ten screens away from each other; without this the only way to a question is scrolling
 * to it. The map opens as a sheet, which is the one surface a phone has room for.
 */
export function QuestionMap({
  items,
  title,
  showTitle,
}: {
  items: readonly QuestionItem[]
  title: string
  /** The page's own title is out of sight, so this strip is what names the dialogue now. */
  showTitle: boolean
}) {
  const [open, setOpen] = useState(false)
  // The masthead is sticky and the strip sticks under it, not under the window: on a wide
  // screen the top of the window is already taken, and it says so by measurement.
  const inset = useChromeInset()

  return (
    <>
      {/* The strip is in the flow of the column, not floating over the text, and it takes
          the phone's safe area with it: a line of chrome pinned under a notch is under it. */}
      <div
        style={{ top: inset }}
        /* On a phone the strip runs edge to edge, because there the column does too; from
           `sm` up the column is narrower than the window and a strip wider than the text it
           covers is a bar with no reason for its extra inches. */
        className="sticky z-10 -mx-4 flex min-h-11 items-center gap-3 border-b border-rule bg-paper px-4 pt-[env(safe-area-inset-top)] sm:mx-0 sm:px-0 lg:hidden"
      >
        {/* The name is always in place, so it cannot move the strip when it arrives; only
            its ink does. `truncate` keeps one line whatever the dialogue is called. */}
        <p
          aria-hidden={!showTitle}
          title={title}
          className={`min-w-0 flex-1 truncate text-caption leading-4 text-ink-soft transition-opacity duration-150 ease-out-quick ${
            showTitle ? 'opacity-100' : 'opacity-0'
          }`}
        >
          {title}
        </p>
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-expanded={open}
          aria-haspopup="dialog"
          className={`-mr-2 flex min-h-11 shrink-0 items-center gap-1.5 rounded-control border border-transparent px-2 text-caption text-ink-soft transition-colors duration-150 ease-out-quick can-hover:${HOVER_STEP} can-hover:text-ink focus-visible:border-marker focus-visible:bg-marker-soft/60 focus-visible:outline-none`}
        >
          Вопросы
          <span className="numeric font-mono text-ink-faint">{items.length}</span>
        </button>
      </div>

      {open ? (
        <Sheet label="Вопросы диалога" onDismiss={() => setOpen(false)}>
          {/* The sheet says what it is and nothing else: the dialogue's name is already on
              the strip this sheet came out of, and a serif title here printed the same
              words twice within one screen. */}
          <header className="flex items-center gap-2 border-b border-rule px-4 py-2">
            <p className="rule-label min-w-0 flex-1 truncate" title="Вопросы диалога">
              Вопросы диалога
            </p>
            <CloseButton label="Закрыть вопросы" onClick={() => setOpen(false)} className="-mr-2" />
          </header>
          <div className="flex min-h-0 flex-1 flex-col px-4 py-3">
            <QuestionIndex items={items} variant="sheet" onJump={() => setOpen(false)} />
          </div>
        </Sheet>
      ) : null}
    </>
  )
}
