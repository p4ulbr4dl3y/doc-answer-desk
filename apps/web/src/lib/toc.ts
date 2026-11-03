import { useEffect, useRef, useState } from 'react'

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
