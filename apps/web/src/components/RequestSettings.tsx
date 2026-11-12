import type { ReactNode } from 'react'

import type { ChatSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'

import { Select } from './select'
import { Button, Checkbox } from './ui'

const K_OPTIONS = [5, 10, 20, 50]
const PER_DOCUMENT_OPTIONS = [1, 2, 3, 5]
/** `off` is the pipeline's default: a second model loop is asked for, never assumed. */
const DEEP_OPTIONS = [
  { value: 'off', label: 'выкл' },
  { value: 'auto', label: 'после отказа' },
]

const PLACES = K_OPTIONS.map((value) => ({ value: String(value), label: String(value) }))
// The row is 264px wide: «без ограничения» and «Из одного документа» do not share a line,
// and a knob that wraps its own label reads as two knobs. «любое» says the same thing in a
// third of the room; the select's accessible name still spells the whole rule out.
const PER_DOCUMENT = [
  { value: '', label: 'любое' },
  ...PER_DOCUMENT_OPTIONS.map((value) => ({ value: String(value), label: String(value) })),
]

/** The line of a knob: what it is on the left, what it is set to on the right. */
function Knob({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-small text-ink-soft">{label}</span>
      {children}
    </div>
  )
}

/**
 * How wide the answer looks, in the reader's words. The defaults are the pipeline's, so an
 * untouched popover changes nothing; narrowing it is a deliberate, visible choice.
 *
 * The two knobs are the content of the popover, not something to disclose inside the thing
 * that was already opened to reach them, and they read as lines rather than as two more
 * form fields: the panel is 288px wide, and a full-width box around the number `10` takes a
 * row to say what the label beside it already said.
 */
export function RequestSettings({
  value,
  hasDocuments,
  onChange,
  showStrict = true,
  deepAvailable = false,
}: {
  value: ChatSearch
  hasDocuments: boolean
  onChange: (patch: ChatSearch) => void
  /** Search has no document scope; chat does. */
  showStrict?: boolean
  /** The built pipeline holds a second answerer: without one the knob would do nothing. */
  deepAvailable?: boolean
}) {
  const k = value.k ?? DEFAULT_SEARCH_K
  const strict = hasDocuments && value.strict !== false
  const narrowed =
    value.strict === false ||
    value.k !== undefined ||
    value.max_per_document !== undefined ||
    value.escalation !== undefined

  function reset() {
    // `undefined` is the pipeline's own value: sending it back is how "the default" is
    // said, and it keeps the request free of numbers the reader never chose.
    onChange({
      strict: undefined,
      k: undefined,
      max_per_document: undefined,
      escalation: undefined,
    })
  }

  return (
    <div className="space-y-3">
      {showStrict ? (
        <div>
          <label className="flex min-h-11 items-center gap-2 md:min-h-0">
            <Checkbox
              checked={strict}
              disabled={!hasDocuments}
              onChange={(next) => onChange({ strict: next ? undefined : false })}
            />
            <span
              className={hasDocuments ? 'text-small text-ink-soft' : 'text-small text-ink-faint'}
            >
              Только по выбранным документам
            </span>
          </label>
          {/* A disabled control that does not say why reads as a bug. */}
          {hasDocuments ? null : (
            <p className="mt-1 pl-6 text-caption text-ink-faint">
              Доступно, когда выбраны документы.
            </p>
          )}
        </div>
      ) : null}

      <div className={showStrict ? 'border-t border-rule pt-2.5' : ''}>
        <p className="rule-label">Поиск</p>
        <div className="mt-1">
          <Knob label="Фрагментов в ответе">
            <Select
              variant="inline"
              value={String(k)}
              onChange={(next) => onChange({ k: Number(next) })}
              label="Сколько фрагментов показать"
              options={PLACES}
            />
          </Knob>
          <Knob label="Из одного документа">
            <Select
              variant="inline"
              value={value.max_per_document?.toString() ?? ''}
              onChange={(next) => onChange({ max_per_document: next ? Number(next) : undefined })}
              label="Не больше фрагментов из одного документа"
              options={PER_DOCUMENT}
            />
          </Knob>
          {/* A knob the deployment cannot honour is not drawn at all: `auto` against a
              one-answerer pipeline is accepted and does nothing, so offering it would
              spend the reader's minute to return the refusal they already read. */}
          {deepAvailable ? (
            <Knob label="Глубокий поиск">
              <Select
                variant="inline"
                value={value.escalation === 'auto' ? 'auto' : 'off'}
                onChange={(next) => onChange({ escalation: next === 'auto' ? 'auto' : undefined })}
                label="Второй проход после отказа"
                options={DEEP_OPTIONS}
              />
            </Knob>
          ) : null}
        </div>
      </div>

      {/* Only when there is something to undo: a permanent «Сбросить» would be a button
          that does nothing on every visit, and the panel is small enough to notice. */}
      {narrowed ? (
        <div className="border-t border-rule pt-2">
          <Button variant="ghost" size="sm" onClick={reset} className="-ml-2">
            Сбросить
          </Button>
        </div>
      ) : null}
    </div>
  )
}
