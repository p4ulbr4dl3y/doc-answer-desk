import type { ChatSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'

import { Select } from './ui'

const K_OPTIONS = [5, 10, 20, 50]
const PER_DOCUMENT_OPTIONS = [1, 2, 3, 5]

const PLACES = K_OPTIONS.map((value) => ({ value: String(value), label: String(value) }))
const PER_DOCUMENT = [
  { value: '', label: 'без ограничения' },
  ...PER_DOCUMENT_OPTIONS.map((value) => ({ value: String(value), label: String(value) })),
]

/**
 * How wide the answer looks, in the reader's words. The defaults are the pipeline's, so
 * an untouched popover changes nothing; narrowing it is a deliberate, visible choice.
 * Retrieval knobs are not a reader's decision, so they live under "Дополнительно" and
 * stay closed until someone asks for them.
 */
export function RequestSettings({
  value,
  hasDocuments,
  onChange,
  showStrict = true,
}: {
  value: ChatSearch
  hasDocuments: boolean
  onChange: (patch: ChatSearch) => void
  /** Search has no document scope; chat does. */
  showStrict?: boolean
}) {
  const k = value.k ?? DEFAULT_SEARCH_K
  const strict = hasDocuments && value.strict !== false

  return (
    <div className="space-y-3">
      {showStrict ? (
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={strict}
            disabled={!hasDocuments}
            onChange={(event) => onChange({ strict: event.target.checked ? undefined : false })}
            className="mt-0.5 size-4 rounded-control accent-ink"
          />
          <span className={hasDocuments ? 'text-small text-ink-soft' : 'text-small text-ink-faint'}>
            Только по выбранным документам
          </span>
        </label>
      ) : null}

      <details className={showStrict ? 'border-t border-rule pt-2.5' : ''}>
        <summary className="cursor-pointer select-none text-small text-ink-soft transition-colors hover:text-ink">
          Дополнительно
        </summary>
        <div className="mt-3 space-y-3">
          <div className="space-y-1">
            <span className="block text-small text-ink-soft">Сколько мест найти</span>
            <Select
              value={String(k)}
              onChange={(next) => onChange({ k: Number(next) })}
              label="Сколько мест найти"
              options={PLACES}
            />
          </div>

          <div className="space-y-1">
            <span className="block text-small text-ink-soft">Не больше с одного документа</span>
            <Select
              value={value.max_per_document?.toString() ?? ''}
              onChange={(next) => onChange({ max_per_document: next ? Number(next) : undefined })}
              label="Не больше с одного документа"
              options={PER_DOCUMENT}
            />
          </div>
        </div>
      </details>
    </div>
  )
}
