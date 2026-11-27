import { useEffect, useState } from 'react'

import type { LiveStep } from '@/api/queries'
import { DEEP_PASS } from '@/lib/escalation'
import { chunksLabel } from '@/lib/format'

import { Button } from './ui'

type Stage = {
  kind: string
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

/**
 * The word for a move this build has no stage for.
 *
 * The kind comes from whichever answerer plugin answered, so a plugin whose steps are its
 * own (`plan`, `verify`, `tool_call`) is a normal case, not a malformed frame. Such a step
 * is shown after the named stages instead of being dropped: a turn that searched and found
 * something must not read as a turn that did nothing (ADR-0077).
 */
const UNNAMED_STEP = 'Работаю над ответом'

/** The first stage, before the pipeline said anything. */
const SEARCHING = 'Ищу в документах'

/** What a stalled turn is, in one sentence a screen reader can read out. */
const STALLED = 'Модель не отвечает. Вопрос можно повторить.'

/** A wait shorter than this is not worth a progress list: it would flash and vanish. */
const SHOW_AFTER_MS = 150

/**
 * Silence long enough to be a state rather than a pause.
 *
 * A model that is working answers in seconds and a tool call reports itself, so half a
 * minute with no event at all is a turn that died - the connection is open, nothing is
 * coming. Below this the same words would be shown during a normal slow answer, which
 * teaches the reader to ignore them.
 */
const SILENCE_MS = 30_000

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
 * One clock for the whole list: a second timer per row would tick at a different moment
 * and print two different seconds for the same wait.
 */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [active])
  return now
}

/**
 * A clock, not a progress bar: the wait has no known length, and a bar that fills on a
 * guess lies. It is `aria-hidden` because a ticking number is not an announcement.
 */
function Elapsed({ now, from }: { now: number; from: number }) {
  const seconds = Math.max(0, Math.round((now - from) / 1000))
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
 * The hand-off to a deeper answerer is a second pass, not a second list: the first pass
 * refused, so its stages are finished news, and what the reader waits for now is the deep
 * one. The list therefore shows the pass that is running and names it above.
 *
 * The list is `aria-hidden`, and the stage is announced through the turn's one live region:
 * a screen reader reading three rows that change every second is noise. The words are handed
 * up (`onAnnounce`) rather than spoken here, because a live region that appears already
 * carrying its text is never announced - the region has to exist before the stage changes.
 */
export function LiveSteps({
  steps,
  phase,
  startedAt,
  lastEventAt,
  deepStartedAt = null,
  onAnnounce,
  onRetry,
}: {
  steps: LiveStep[]
  phase: 'streaming' | 'done'
  startedAt: number
  lastEventAt?: number
  /** When the hand-off to the deeper answerer arrived; `null` while one pass runs. */
  deepStartedAt?: number | null
  /** The stage as one sentence, for the turn's live region. */
  onAnnounce?: (text: string) => void
  /** The exit from a turn that stopped talking. */
  onRetry?: () => void
}) {
  const visible = useDelay(phase === 'streaming')
  const running = phase === 'streaming'
  const now = useNow(visible && running)
  // A caller that reports no liveness is a caller with nothing to report: the silence
  // starts when this list appeared, not in 1970.
  const [mountedAt] = useState(() => Date.now())
  const lastSeen = lastEventAt ?? mountedAt

  // The hand-off is a step of its own; its index splits the two passes.
  const handOff = steps.findIndex((step) => step.kind === 'escalate')
  const current = handOff === -1 ? steps : steps.slice(handOff + 1)
  // The deep pass counts its own wait: the first pass's seconds are already spent, and a
  // clock that carried them over would claim the second pass is almost instant.
  const clockFrom = deepStartedAt ?? startedAt

  const stalled = running && now - lastSeen > SILENCE_MS

  const byKind = new Map<string, LiveStep>()
  for (const step of current) byKind.set(step.kind, step)

  // A move the named stages do not cover keeps its own row, after them and in arrival order.
  const extra: Stage[] = current
    .map((step) => step.kind)
    .filter((kind, index, kinds) => kinds.indexOf(kind) === index)
    .filter((kind) => !STAGES.some((stage) => stage.kind === kind))
    .map((kind) => ({ kind, label: UNNAMED_STEP, optional: true }))

  const shown = [...STAGES.filter((stage) => !stage.optional || byKind.has(stage.kind)), ...extra]
  let started = -1
  shown.forEach((stage, index) => {
    if (byKind.has(stage.kind)) started = index
  })

  const label = started === -1 ? 'Пишу ответ' : (shown[started]?.label ?? 'Пишу ответ')
  const found = current.reduce((count, step) => count + step.hits.length, 0)

  // One sentence per stage, not per frame: the string is the same on every tick of the
  // clock, so the live region only speaks when the stage really changed.
  const announcement = !visible
    ? ''
    : stalled
      ? STALLED
      : steps.length === 0
        ? SEARCHING
        : handOff === -1
          ? label
          : `${DEEP_PASS}. ${label}`
  useEffect(() => {
    onAnnounce?.(announcement)
  }, [announcement, onAnnounce])

  if (!visible) return null

  if (stalled) {
    return (
      <div className="px-1 py-2">
        <div className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 font-mono text-caption">
          <p aria-hidden="true" className="flex items-baseline gap-2 text-ink">
            <span className="w-2.5 shrink-0 text-center">○</span>
            <span>Модель не отвечает</span>
            <Elapsed now={now} from={clockFrom} />
          </p>
          {onRetry ? (
            <Button size="sm" variant="secondary" onClick={onRetry}>
              Повторить
            </Button>
          ) : null}
        </div>
      </div>
    )
  }

  // Before the pipeline's first event there is nothing to list: one line is the whole
  // truth, and two empty circles would claim a plan the turn has not started.
  if (steps.length === 0) {
    return (
      <div className="px-1 py-2">
        <p aria-hidden="true" className="flex items-baseline gap-2 font-mono text-caption text-ink">
          <span className="w-2.5 shrink-0 text-center motion-safe:animate-pulse">●</span>
          <span>Ищу в документах</span>
          <Elapsed now={now} from={startedAt} />
        </p>
      </div>
    )
  }

  return (
    <div className="px-1 py-2">
      {handOff === -1 ? null : (
        <p className="flex items-baseline gap-2 pb-1 font-mono text-caption text-ink">
          <span>{DEEP_PASS}</span>
          {found > 0 ? <span className="text-ink-faint">· {chunksLabel(found)}</span> : null}
          <Elapsed now={now} from={clockFrom} />
        </p>
      )}
      <ol aria-hidden="true" className="space-y-1.5 font-mono text-caption text-ink-faint">
        {shown.map((stage, index) => {
          const done = !running || index < started
          const active = running && index === started
          const step = byKind.get(stage.kind)
          // Only a stage that found something says how much: "3 фрагмента" on the search,
          // never a count on the writing itself.
          const hits = step && step.hits.length > 0 ? chunksLabel(step.hits.length) : null
          return (
            <li
              key={stage.kind}
              className={`flex w-full items-baseline gap-2 ${active ? 'text-ink' : ''}`}
            >
              <span className="w-2.5 shrink-0 text-center">{done ? '✓' : active ? '●' : '○'}</span>
              <span className={active ? 'motion-safe:animate-pulse' : undefined}>
                {stage.label}
              </span>
              {hits ? <span className="text-ink-faint">· {hits}</span> : null}
              {active && handOff === -1 ? <Elapsed now={now} from={startedAt} /> : null}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
