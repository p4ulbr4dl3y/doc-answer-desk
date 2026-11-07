import { useEffect, useRef } from 'react'

import { useActiveTurn } from '@/hooks/useActiveTurn'
import { useMoreBelow } from '@/hooks/useMoreBelow'
import { OPTION_HOVER } from '@/lib/listbox'
import { revealInBox, scrollBehavior } from '@/lib/scroll'

const QUESTION_ROW =
  '-ml-4 rounded-control border-l-2 py-1 pr-4 pl-4 transition-colors duration-150 ease-out-quick' // design-allow: R9 ADR-0064

export type QuestionItem = {
  seq: number
  text: string
  /**
   * The question's place in the dialogue — not in the list. A dialogue longer than one
   * page arrives in windows, and the window has no right to call its first question «1»
   * when the dialogue asked ten before it.
   */
  number: number
}

/** Scroll like a person: smooth unless it has been asked not to move things. */
function jumpTo(seq: number) {
  const turn = document.getElementById(`turn-${seq}`)
  turn?.scrollIntoView({ block: 'start', behavior: scrollBehavior() })
  // The address keeps pointing at the question — a reload or a shared link lands there —
  // but walking the index must not fill the browser history: Back belongs to the dialogue,
  // not to the last eight questions visited.
  window.history.replaceState(null, '', `#turn-${seq}`)
}

/**
 * The dialogue's table of contents: the questions, numbered, with the one the reader is in
 * marked. It scrolls inside itself once a dialogue is long enough to overflow the window,
 * because an index taller than the window cannot stay beside the text it indexes.
 */
export function QuestionIndex({
  items,
  title,
  showTitle = false,
  variant = 'rail',
  onJump,
}: {
  items: readonly QuestionItem[]
  /** The dialogue the map belongs to — the one line of chrome the map is allowed. */
  title?: string
  /**
   * Whether the page's own title has left the window. The rail has one line for its
   * chrome: while the dialogue still names itself at the top of the column, that line says
   * what the list is; once the title is gone, it says whose list it is.
   */
  showTitle?: boolean
  /**
   * `rail` stands in the margin beside the text and scrolls by itself; `sheet` fills the
   * dialogue's own sheet on a phone, where the surface around it is the scroller.
   */
  variant?: 'rail' | 'sheet'
  /** A jump inside a sheet has to close it, or the reader jumps into the page behind it. */
  onJump?: () => void
}) {
  const rail = variant === 'rail'
  const active = useActiveTurn(items.map((item) => item.seq))
  const listRef = useRef<HTMLOListElement>(null)
  /** A dialogue with more questions than the window holds keeps its own scrollbar. */
  const more = useMoreBelow(listRef, items.length)

  // «Вы здесь» is worth nothing if it is off the bottom of the index. The list follows the
  // reader by the smallest step that brings the question back into view — never the page,
  // which is where the reader actually is.
  useEffect(() => {
    const list = listRef.current
    if (!list || active === null) return
    const row = list.querySelector<HTMLElement>(`[data-seq="${active}"]`)
    if (!row) return
    list.scrollTop = revealInBox(
      list.getBoundingClientRect(),
      row.getBoundingClientRect(),
      list.scrollTop,
    )
  }, [active])

  return (
    <nav
      aria-label="Вопросы диалога"
      className={rail ? 'sticky top-20' : 'flex min-h-0 flex-1 flex-col'}
    >
      {/* One line, and it never carries the same words twice: the label while the title is
          above it, the title once the title is not. Both are 12/16, so the swap cannot
          move the questions under it. In a sheet the sheet's own header names the map, and
          a label there would be the same words twice. */}
      {rail ? (
        <p
          title={title}
          className={
            showTitle && title ? 'truncate text-caption leading-4 text-ink-soft' : 'rule-label'
          }
        >
          {showTitle && title ? title : 'Вопросы'}
        </p>
      ) : null}
      {/* The label stays outside the scroll area, so a long index does not lose its name. */}
      {/* A scroll box clips sideways too, so the margin the marker hangs into has to be
          inside this box: `-ml-4 pl-4` moves the clip edge out with it. */}
      <ol
        ref={listRef}
        className={`mt-2.5 -ml-4 space-y-1 overflow-y-auto overscroll-contain pl-4 ${
          rail ? 'max-h-[calc(100dvh-9rem)]' : 'min-h-0 flex-1'
        } ${more ? 'scroll-shade' : ''}`}
      >
        {items.map((item) => {
          const here = item.seq === active
          return (
            <li
              key={item.seq}
              data-seq={item.seq}
              /* The marker hangs into the margin on the left so the numbers stay on the
                 column's edge with «Вопросы»; on the right it stops at the column and keeps
                 a real inset, or the last word wraps flush against the edge. */
              /* Focus takes the app's ring, not a second marker: the fill and the rail say
                 «you are reading this question», and a keyboard walk has to be able to say
                 something else — which question Enter would take. The ring rides the whole
                 row, so it wraps the number instead of cutting the gutter in two; it is
                 drawn inside the row because the list scrolls, and a scroll box clips an
                 outline off its sides — in the light theme that left two floating rules. */
              className={`${QUESTION_ROW} group ${
                here ? 'border-marker bg-marker-soft/60' : 'border-transparent'
              } has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ink has-[:focus-visible]:ring-inset`}
            >
              <div className="flex items-baseline gap-2">
                {/* A fixed gutter, right-aligned: the tenth question would otherwise push
                    every question under it half a digit to the right, and the rail would
                    lose the one edge its rows are read against. */}
                <span
                  className={`numeric min-w-4 shrink-0 text-right font-mono text-micro transition-colors duration-150 ease-out-quick ${
                    here
                      ? 'text-ink'
                      : 'text-ink-faint can-hover:group-hover:text-ink group-has-[:focus-visible]:text-ink'
                  }`}
                >
                  {item.number}
                </span>
                <a
                  href={`#turn-${item.seq}`}
                  /* Two lines cut a long question; the whole of it stays a hover away. */
                  title={item.text}
                  aria-current={here ? 'true' : undefined}
                  onClick={(event) => {
                    event.preventDefault()
                    jumpTo(item.seq)
                    onJump?.()
                  }}
                  /* The whole row is the target on a touch screen; under a mouse the line
                     itself is enough, so the row keeps its compact height there. */
                  /* The row's mark is the focus mark, so the browser's ink ring is a second
                     frame inside the first: it starts at the number's right edge and cuts
                     the gutter in two. The marker is 11.5:1 against the paper — the ring
                     was never what made the row visible (ADR-0064). */
                  className={`flex min-h-11 min-w-0 flex-1 items-center rounded-control text-caption leading-4 transition-colors duration-150 ease-out-quick focus-visible:outline-none md:min-h-7 ${
                    here ? 'text-ink' : `text-ink-soft ${OPTION_HOVER}`
                  }`}
                >
                  <span className="line-clamp-2" title={item.text}>
                    {item.text}
                  </span>
                </a>
              </div>
            </li>
          )
        })}
      </ol>
    </nav>
  )
}
