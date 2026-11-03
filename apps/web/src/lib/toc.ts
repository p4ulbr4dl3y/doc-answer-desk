import { useEffect, useRef, useState, type RefObject } from 'react'

/**
 * The dialogue's table of contents has one job beyond listing the questions: saying which
 * one the reader is in. A list of links without that is a map without "you are here".
 *
 * The reader is «in» a question once its turn has crossed the line they are reading from.
 * The line is not the top of the window — a turn that sits under the sticky header has not
 * been reached yet — but it is not the bottom either: a third of the way down is roughly
 * where the eye is, so a question that has only just entered the screen at the top does not
 * claim the reader while the previous answer fills the rest of it.
 */
export const ACTIVE_LINE = 112

/** Where the reading line falls in a window of this height, never above the header. */
export function readingLine(viewportHeight: number): number {
  return Math.max(ACTIVE_LINE, Math.round(viewportHeight / 3))
}

export type Anchor = {
  /** The turn's sequence number, as the journal records it. */
  seq: number
  /** Where the turn starts, in window coordinates. */
  top: number
}

/**
 * The last question whose turn is above the line, or `null` before the first one.
 *
 * `anchors` must arrive in document order — that order is the truth, not the numbers:
 * `pickActive` never sorts, so a page that renders turns out of order is visible as a bug
 * instead of being quietly repaired into a wrong answer.
 */
export function pickActive(anchors: readonly Anchor[], line: number = ACTIVE_LINE): number | null {
  let active: number | null = null
  for (const anchor of anchors) {
    if (anchor.top <= line) active = anchor.seq
  }
  return active
}

function parse(seqs: readonly number[]): Anchor[] {
  return seqs.map((seq) => {
    const turn = document.getElementById(`turn-${seq}`)
    return { seq, top: turn ? turn.getBoundingClientRect().top : Number.POSITIVE_INFINITY }
  })
}

/**
 * Which question the reader has reached, measured on scroll.
 *
 * Scroll position is read inside `requestAnimationFrame` and written once per frame, so a
 * fast page scroll does not re-render the index for every event.
 */
export function useActiveTurn(seqs: readonly number[], line?: number): number | null {
  const [active, setActive] = useState<number | null>(null)
  // The effect must not re-subscribe on every render, so it hangs off a description of the
  // question list rather than the array; the newest list is read from a ref inside the
  // measurement, where it is always current.
  const latest = useRef(seqs)
  useEffect(() => {
    // Written in an effect, not during render: refs are for effects to read, not state the
    // render already has.
    latest.current = seqs
  })
  const key = `${seqs.length}:${seqs[0] ?? ''}:${seqs[seqs.length - 1] ?? ''}`

  useEffect(() => {
    let frame = 0
    const measure = () => {
      frame = 0
      setActive(pickActive(parse(latest.current), line ?? readingLine(window.innerHeight)))
    }
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(measure)
    }
    measure()
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    return () => {
      if (frame) cancelAnimationFrame(frame)
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
    }
  }, [key, line])

  return active
}

/**
 * An index is a map, and a map is worth its margin only when the territory is bigger than
 * the window. One question is not a map: it is the question, printed a second time, with
 * «вы здесь» pointing at the only place there is.
 *
 * Three turns never fit — in this design a turn is an answer plus its sources, and three of
 * them run past a laptop window. Two is where counting proves nothing: two short exchanges
 * fit on one screen and the index repeats what is already visible, while two long answers
 * do not, and then jumping between them is the whole point. So the second question is
 * decided by the window, not by the arithmetic.
 */
export const INDEX_MIN = 2
export const INDEX_MANY = 3

/** Whether a dialogue of `count` questions, `height` tall, earns its index. */
export function indexWorthIt(count: number, height: number, windowHeight: number): boolean {
  if (count < INDEX_MIN) return false
  if (count >= INDEX_MANY) return true
  return height > windowHeight
}

/**
 * Whether this dialogue earns an index, measured rather than guessed.
 *
 * The messages are measured, not the page: the page also holds the composer resting on its
 * bottom edge, and a field the reader can already see must not be the thing that tips the
 * count. The measurement follows the dialogue while an answer streams and while older
 * messages fold in, so the verdict does not wait for a resize.
 */
export function useIndexWorthIt(count: number, ref: RefObject<HTMLElement | null>): boolean {
  const [box, setBox] = useState({ height: 0, windowHeight: 0 })
  useEffect(() => {
    const read = () => {
      const height = ref.current?.scrollHeight ?? 0
      const windowHeight = window.innerHeight
      setBox((prev) =>
        prev.height === height && prev.windowHeight === windowHeight
          ? prev
          : { height, windowHeight },
      )
    }
    read()
    window.addEventListener('resize', read)
    const node = ref.current
    const observer = node && typeof ResizeObserver === 'function' ? new ResizeObserver(read) : null
    if (node && observer) observer.observe(node)
    return () => {
      window.removeEventListener('resize', read)
      observer?.disconnect()
    }
    // The first read happens before the dialogue has loaded, when there is no node to
    // measure yet; `count` brings the effect back once there is one, and the observer takes
    // over from there.
  }, [ref, count])
  return indexWorthIt(count, box.height, box.windowHeight)
}
