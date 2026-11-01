import type { LiveStep } from '@/api/queries'
import type { Citation } from '@/api/types'

/** A step as the screen shows it: live fragments when they arrived, a count otherwise. */
export type StepView = {
  step: number
  kind: string
  query: string
  hits: Citation[]
  /** Stored steps keep only the number of fragments; live steps carry the fragments. */
  count?: number
  durationMs?: number
}

export function asStepView(step: LiveStep): StepView {
  return { ...step, count: step.hits.length }
}

/** Stored steps carry counts, not fragments: same view, honest summary. */
export function storedSteps(
  steps: readonly { step: number; kind: string; query: string; hits: number }[],
): StepView[] {
  return steps.map((step) => ({
    step: step.step,
    kind: step.kind,
    query: step.query,
    hits: [],
    count: step.hits,
  }))
}
