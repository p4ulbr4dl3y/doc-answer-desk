/** The name of the second pass. One name, because the steps and the answer both say it. */
export const DEEP_PASS = 'Глубокий поиск'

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
