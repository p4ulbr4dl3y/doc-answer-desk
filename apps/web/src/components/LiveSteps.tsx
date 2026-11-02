import { useEffect, useState } from 'react'

import type { LiveStep } from '@/api/queries'
import type { StepKind } from '@/api/stream'
import { chunksLabel } from '@/lib/format'

type Stage = {
  kind: StepKind
  label: string
  /** A stage the pipeline reports only sometimes: it is listed when it happened, not before. */
  optional?: boolean
}

/**
 * The order the answer is built in. `retrieve` and `generate` always happen; the two in
 * between are listed only when the turn reported them, so a short question does not show
 * a stage that never ran. The words are the reader's, not the pipeline's: no step ids, no
 * durations in milliseconds, no query strings.
 */
const STAGES: Stage[] = [
  { kind: 'retrieve', label: 'Ищу в документах' },
  { kind: 'tool_search', label: 'Уточняю запрос', optional: true },
  { kind: 'rerank', label: 'Отбираю фрагменты', optional: true },
  { kind: 'generate', label: 'Пишу ответ' },
]

/** A wait shorter than this is not worth a progress list: it would flash and vanish. */
const SHOW_AFTER_MS = 900

function useDelay(active: boolean): boolean {
  const [shown, setShown] = useState(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setShown(active), SHOW_AFTER_MS)
    return () => window.clearTimeout(timer)
  }, [active])
  // A stage list that arrives after the answer would be a flash of history: it is only
  // shown while there is still something to wait for.
  return shown && active
}

/**
 * A clock, not a progress bar: the wait has no known length, and a bar that fills on a
 * guess lies. It is `aria-hidden` because a ticking number is not an announcement.
 */
function Elapsed({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const seconds = Math.max(0, Math.round((now - startedAt) / 1000))
  return (
    <span className="numeric ml-auto shrink-0 font-mono text-caption text-ink-faint">
      {seconds} с
    </span>
  )
}

/**
 * What the turn is doing, in the reader's words.
 *
 * One line was honest but silent: a minute of "Ищу в документах…" is indistinguishable
 * from a request that died. The list is driven by the stream's own `step` and `hits`
 * events, so nothing here is guessed; a turn that finishes in 400ms never shows it.
 *
 * The list is `aria-hidden` and the current stage is announced once through a single
 * live region: a screen reader reading three rows that change every second is noise.
 */
export function LiveSteps({
  steps,
  phase,
  startedAt,
}: {
  steps: LiveStep[]
  phase: 'streaming' | 'done'
  startedAt: number
}) {
  const visible = useDelay(phase === 'streaming')
  if (!visible) return null

  // Before the pipeline's first event there is nothing to list: one line is the whole
  // truth, and two empty circles would claim a plan the turn has not started.
  if (steps.length === 0) {
    return (
      <div className="px-1 py-2">
        <p aria-hidden="true" className="flex items-baseline gap-2 font-mono text-caption text-ink">
          <span className="w-2.5 shrink-0 text-center motion-safe:animate-pulse">●</span>
          <span>Ищу в документах</span>
          <Elapsed startedAt={startedAt} />
        </p>
        <p role="status" className="sr-only">
          Ищу в документах
        </p>
      </div>
    )
  }

  const byKind = new Map<StepKind, LiveStep>()
  for (const step of steps) byKind.set(step.kind, step)

  const shown = STAGES.filter((stage) => !stage.optional || byKind.has(stage.kind))
  let started = -1
  shown.forEach((stage, index) => {
    if (byKind.has(stage.kind)) started = index
  })

  const current = started === -1 ? 'Ищу в документах' : (shown[started]?.label ?? 'Пишу ответ')
  const running = phase === 'streaming'

  return (
    <div className="px-1 py-2">
      <ol aria-hidden="true" className="space-y-1.5 font-mono text-caption text-ink-faint">
        {shown.map((stage, index) => {
          const done = !running || index < started
          const active = running && index === started
          const step = byKind.get(stage.kind)
          // Only a stage that found something says how much: "3 фрагмента" on the search,
          // never a count on the writing itself.
          const found = step && step.hits.length > 0 ? chunksLabel(step.hits.length) : null
          return (
            <li
              key={stage.kind}
              className={`flex w-full items-baseline gap-2 ${active ? 'text-ink' : ''}`}
            >
              <span className="w-2.5 shrink-0 text-center">{done ? '✓' : active ? '●' : '○'}</span>
              <span className={active ? 'motion-safe:animate-pulse' : undefined}>
                {stage.label}
              </span>
              {found ? <span className="text-ink-faint">· {found}</span> : null}
              {active ? <Elapsed startedAt={startedAt} /> : null}
            </li>
          )
        })}
      </ol>
      <p role="status" className="sr-only">
        {running ? current : 'Ответ готов.'}
      </p>
    </div>
  )
}
