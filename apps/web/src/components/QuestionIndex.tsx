import { useActiveTurn } from '@/lib/toc'

export type QuestionItem = {
  seq: number
  text: string
}

/** Scroll like a person: smooth unless it has been asked not to move things. */
function jumpTo(seq: number) {
  const turn = document.getElementById(`turn-${seq}`)
  // Not every environment has the query (and a test one has no reason to answer it).
  const still =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  turn?.scrollIntoView({ block: 'start', behavior: still ? 'auto' : 'smooth' })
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
export function QuestionIndex({ items }: { items: readonly QuestionItem[] }) {
  const active = useActiveTurn(items.map((item) => item.seq))

  return (
    <nav aria-label="Вопросы диалога" className="sticky top-20">
      <p className="rule-label">Вопросы</p>
      {/* The label stays outside the scroll area, so a long index does not lose its name. */}
      {/* A scroll box clips sideways too, so the margin the marker hangs into has to be
          inside this box: `-ml-4 pl-4` moves the clip edge out with it. */}
      <ol className="mt-2.5 -ml-4 max-h-[calc(100dvh-9rem)] space-y-1 overflow-y-auto overscroll-contain pl-4">
        {items.map((item, index) => {
          const here = item.seq === active
          return (
            <li
              key={item.seq}
              /* The marker hangs into the margin on the left so the numbers stay on the
                 column's edge with «Вопросы»; on the right it stops at the column and keeps
                 a real inset, or the last word wraps flush against the edge. */
              className={`-ml-4 rounded-control py-1 pr-4 pl-4 transition-colors duration-150 ease-out-quick ${
                here ? 'bg-marker-soft/60' : ''
              }`}
            >
              <div className="flex gap-2">
                <span
                  className={`numeric mt-[0.15em] shrink-0 font-mono text-micro ${
                    here ? 'text-ink' : 'text-ink-faint'
                  }`}
                >
                  {index + 1}
                </span>
                <a
                  href={`#turn-${item.seq}`}
                  /* Two lines cut a long question; the whole of it stays a hover away. */
                  title={item.text}
                  aria-current={here ? 'true' : undefined}
                  onClick={(event) => {
                    event.preventDefault()
                    jumpTo(item.seq)
                  }}
                  className={`line-clamp-2 text-caption leading-4 transition-colors duration-150 ease-out-quick ${
                    here ? 'text-ink' : 'text-ink-soft'
                  } can-hover:text-ink`}
                >
                  {item.text}
                </a>
              </div>
            </li>
          )
        })}
      </ol>
    </nav>
  )
}
