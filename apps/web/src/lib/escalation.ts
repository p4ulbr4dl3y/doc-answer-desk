/** The name of the second pass. One name, because the steps and the answer both say it. */
export const DEEP_PASS = 'Глубокий поиск'

/**
 * The first pass's refusal, when the answer beside it does not already say it.
 *
 * The fold above a deep answer exists so the refusal the deeper answerer was given stays
 * readable: the two passes write into one record, and glueing them reads as an answer that
 * argues with its own first sentence. A deep pass that never produced an answer answers
 * with the first refusal itself, so the fold is skipped there - the same sentence twice is
 * not a second fact.
 *
 * The candidates are the words the stream folded and, after a reload, the ones the journal
 * kept on the answer; the first non-empty one wins.
 */
export function refusalFold(text: string, ...candidates: (string | null | undefined)[]): string {
  const answer = text.trim()
  for (const candidate of candidates) {
    const refusal = candidate?.trim() ?? ''
    if (!refusal) continue
    return answer.startsWith(refusal) ? '' : refusal
  }
  return ''
}

/**
 * «Глубокий поиск · 42 с» — what the second pass cost, beside the answer it produced.
 *
 * The steps are gone by the time an answer is read, so the one number that explains the
 * wait travels with the name. A pass that finished in under a second says its name alone:
 * «0 с» is a number about the clock, not about the wait.
 */
export function deepSearchLabel(seconds: number): string {
  const spent = Math.round(seconds)
  return spent >= 1 ? `${DEEP_PASS} · ${spent} с` : DEEP_PASS
}
