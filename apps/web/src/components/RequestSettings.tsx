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
        <div>
          <label className="flex items-start gap-2">
            {/* A native checkbox cannot be drawn in this palette: iOS paints it as a dark
                square without a border, which on the dark sheet reads as a hole. */}
            <span className="relative mt-0.5 flex size-4 shrink-0 items-center justify-center">
              <input
                type="checkbox"
                checked={strict}
                disabled={!hasDocuments}
                onChange={(event) => onChange({ strict: event.target.checked ? undefined : false })}
                className="peer size-4 appearance-none rounded-control border border-rule-strong bg-sheet transition-colors checked:border-ink checked:bg-ink disabled:cursor-not-allowed disabled:border-rule-strong disabled:opacity-50"
              />
              <svg
                viewBox="0 0 12 12"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                className="pointer-events-none absolute size-3 text-sheet opacity-0 transition-opacity peer-checked:opacity-100"
              >
                <path d="M2 6.2 4.7 9 10 3.4" />
              </svg>
            </span>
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

      <details className={`group ${showStrict ? 'border-t border-rule pt-2.5' : ''}`}>
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-small text-ink-soft transition-colors can-hover:text-ink [&::-webkit-details-marker]:hidden">
          Дополнительно
          <svg
            viewBox="0 0 12 8"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className="size-3 shrink-0 text-ink-faint transition-transform duration-150 ease-out-quick group-open:rotate-180"
          >
            <path d="M1 1.5 6 6.5l5-5" />
          </svg>
        </summary>
        <div className="mt-3 space-y-3">
          <div className="space-y-1">
            <span className="block text-small text-ink-soft">Сколько фрагментов показать</span>
            <Select
              value={String(k)}
              onChange={(next) => onChange({ k: Number(next) })}
              label="Сколько фрагментов показать"
              options={PLACES}
            />
          </div>

          <div className="space-y-1">
            <span className="block text-small text-ink-soft">
              Не больше фрагментов из одного документа
            </span>
            <Select
              value={value.max_per_document?.toString() ?? ''}
              onChange={(next) => onChange({ max_per_document: next ? Number(next) : undefined })}
              label="Не больше фрагментов из одного документа"
              options={PER_DOCUMENT}
            />
          </div>
        </div>
      </details>
    </div>
  )
}
