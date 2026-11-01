import { useState } from 'react'

import type { Citation } from '@/api/types'
import { cleanSnippet } from '@/lib/answer'
import { pageLabel } from '@/lib/format'
import type { StepView } from '@/lib/steps'

import { Button, Spinner } from './ui'

/** The wire kind is a token; the reader gets the words for it. */
const KIND_LABEL: Record<string, string> = {
  retrieve: 'Поиск по документам',
  tool_search: 'Поиск по документам',
  rerank: 'Отбор лучших фрагментов',
  generate: 'Формулировка ответа',
}

function plural(count: number, one: string, few: string, many: string): string {
  const tail = count % 100
  if (tail >= 11 && tail <= 14) return many
  const last = count % 10
  if (last === 1) return one
  if (last >= 2 && last <= 4) return few
  return many
}

function fragments(count: number): string {
  return `${count} ${plural(count, 'фрагмент', 'фрагмента', 'фрагментов')}`
}

function stepsLabel(count: number): string {
  return `${count} ${plural(count, 'шаг', 'шага', 'шагов')}`
}

function seconds(ms: number): string {
  const value = ms / 1000
  return `${value < 10 ? value.toFixed(1).replace('.', ',') : Math.round(value)} с`
}

/**
 * How the answer was found. While the turn runs the moves are open; afterwards they fold
 * into one line, because the answer is what the reader came for. Expanding shows every
 * fragment a step looked at, including ones that did not become a final citation.
 */
export function LiveSteps({
  steps,
  pending = false,
  onSelect,
}: {
  steps: readonly StepView[]
  pending?: boolean
  onSelect?: (citation: Citation) => void
}) {
  const [open, setOpen] = useState(false)
  const [expanded, setExpanded] = useState<number | null>(null)

  if (steps.length === 0) {
    if (!pending) return null
    return (
      <div role="status" className="max-w-3xl px-1 py-2 text-sm text-ink-soft">
        <Spinner label="Ищу в документах…" />
      </div>
    )
  }

  const total = steps.reduce((sum, step) => sum + (step.hits.length || (step.count ?? 0)), 0)
  const elapsed = steps.reduce((sum, step) => sum + (step.durationMs ?? 0), 0)
  const shown = pending || open

  return (
    <section aria-label="Ход поиска" className="max-w-3xl px-1 py-1">
      {pending ? (
        <p className="flex items-center gap-2 text-sm text-ink-soft">
          <Spinner label="Ход поиска" />
        </p>
      ) : (
        <Button
          variant="ghost"
          size="sm"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
        >
          <span className="numeric font-mono text-[11px] text-ink-faint">
            Проверено {fragments(total)} в {stepsLabel(steps.length)}
            {elapsed > 0 ? ` · ${seconds(elapsed)}` : ''}
          </span>
          <span aria-hidden="true" className="text-ink-faint">
            {open ? '▾' : '▸'}
          </span>
        </Button>
      )}

      {shown ? (
        <ol className="mt-1.5 space-y-2.5 border-l border-rule pl-3.5">
          {steps.map((step) => {
            const count = step.hits.length || (step.count ?? 0)
            const generate = step.kind === 'generate'
            const summary = generate
              ? pending
                ? 'формулирую ответ'
                : 'готово'
              : count > 0
                ? fragments(count)
                : pending
                  ? 'ищу…'
                  : 'ничего не найдено'
            const canExpand = step.hits.length > 0
            return (
              <li key={step.step} className="text-[13.5px] leading-5 text-ink-soft">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                  <span className="font-medium text-ink">
                    {KIND_LABEL[step.kind] ?? 'Работа с документами'}
                  </span>
                  {step.query ? (
                    <span className="font-serif text-ink-soft">«{step.query}»</span>
                  ) : null}
                  <span className="numeric font-mono text-[11px] text-ink-faint">{summary}</span>
                  {canExpand ? (
                    <button
                      type="button"
                      className="-my-2 py-2 text-[11px] font-medium text-ink underline decoration-marker decoration-2 underline-offset-2"
                      aria-expanded={expanded === step.step}
                      onClick={() =>
                        setExpanded((value) => (value === step.step ? null : step.step))
                      }
                    >
                      {expanded === step.step ? 'Скрыть' : 'Показать'}
                    </button>
                  ) : null}
                </div>

                {expanded === step.step ? (
                  <ul className="mt-1.5 space-y-1">
                    {step.hits.map((citation) => (
                      <li key={citation.chunk_id}>
                        <button
                          type="button"
                          onClick={() => onSelect?.(citation)}
                          disabled={!onSelect}
                          className="block w-full rounded-control border border-rule bg-sheet px-2 py-1.5 text-left text-[12px] text-ink-soft transition-colors duration-150 ease-out-quick enabled:hover:border-rule-strong enabled:hover:bg-paper disabled:cursor-default"
                        >
                          <span className="numeric block font-mono text-[11px] text-ink-faint">
                            {pageLabel(citation.page_from, citation.page_to)}
                          </span>
                          <span className="mt-0.5 line-clamp-2 block whitespace-pre-wrap font-serif leading-5">
                            {cleanSnippet(citation.snippet)}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            )
          })}
        </ol>
      ) : null}
    </section>
  )
}
