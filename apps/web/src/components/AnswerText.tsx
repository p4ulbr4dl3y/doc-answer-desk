import { Fragment, useMemo } from 'react'

import type { AnswerPiece } from '@/lib/answer'

/** A full stop or a comma that must not float away from the citation it follows. */
const PUNCTUATION = /^[.,;:!?…]+/

/**
 * The answerer's prose with its citation markers turned into numbered sources.
 *
 * It is one component because there is one way to print a sentence this app stands
 * behind: the answer, a quoted fragment and the verdict of a refusal differ in size and
 * in voice, never in whether a source can be opened from inside them.
 */
export function AnswerText({
  pieces,
  onCite,
  className = 'prose-text',
}: {
  pieces: AnswerPiece[]
  onCite: (number: number) => void
  /** The verdict of a refusal is the same prose in a smaller voice, not prose of its own. */
  className?: string
}) {
  // A full stop after a citation belongs to the sentence, not to the margin. It is drawn
  // inside that citation item's nowrap box, so it can never start a line alone and a reader
  // never meets "на странице 5 ⟦1⟧ ." with a stranded full stop underneath it.
  const { marks, trimmed } = useMemo(() => {
    const marks = new Map<number, string>()
    const trimmed = new Map<number, number>()
    pieces.forEach((piece, index) => {
      if ('text' in piece) return
      const next = pieces[index + 1]
      if (!next || !('text' in next)) return
      const match = next.text.match(PUNCTUATION)
      if (!match) return
      marks.set(index, match[0])
      trimmed.set(index + 1, match[0].length)
    })
    return { marks, trimmed }
  }, [pieces])

  // Citations that sit next to each other are one gesture, not two: "1 2" reads as a
  // pair, and two chips touching edge to edge read as one wide marker with a seam in it.
  const runs = useMemo(() => {
    const out: { at: number; cites: { cite: number; mark: string }[] }[] = []
    pieces.forEach((piece, index) => {
      if ('text' in piece) return
      const last = out.at(-1)
      const cite = { cite: piece.cite, mark: marks.get(index) ?? '' }
      if (last && last.at + last.cites.length === index) last.cites.push(cite)
      else out.push({ at: index, cites: [cite] })
    })
    return out
  }, [pieces, marks])

  const runAt = new Map(runs.map((run) => [run.at, run]))

  return (
    <p className={className}>
      {pieces.map((piece, index) => {
        if ('text' in piece) {
          const cut = trimmed.get(index) ?? 0
          return <span key={index}>{piece.text.slice(cut)}</span>
        }
        const run = runAt.get(index)
        if (!run) return null
        // The anchor looks like a marker stroke on the sentence it supports: that is
        // what it is, and it is the only place the accent colour is allowed to appear.
        return (
          <span key={index} className="cite-run">
            {run.cites.map((item, position) => (
              <Fragment key={`${item.cite}-${position}`}>
                {position > 0 ? <wbr /> : null}
                <span className="cite-item">
                  <button
                    type="button"
                    onClick={() => onCite(item.cite)}
                    aria-label={`Открыть источник ${item.cite}`}
                    className="cite"
                  >
                    {item.cite}
                  </button>
                  {item.mark}
                </span>
              </Fragment>
            ))}
          </span>
        )
      })}
    </p>
  )
}
