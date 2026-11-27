import { useEffect, useRef, useState } from 'react'

import { pickActive, readingLine, type Anchor } from '@/lib/toc'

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
