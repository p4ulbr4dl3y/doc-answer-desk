import type { ChatSearch } from '@/lib/search'
import { DEFAULT_SEARCH_K } from '@/lib/search'

const K_OPTIONS = [5, 10, 20, 50]
const CANDIDATE_OPTIONS = [50, 100, 200]
const PER_DOCUMENT_OPTIONS = [1, 2, 3, 5]

/**
 * How wide the answer looks, in the reader's words. The defaults are the pipeline's, so
 * an untouched popover changes nothing; narrowing it is a deliberate, visible choice.
 */
export function RequestSettings({
  value,
  hasDocuments,
  onChange,
}: {
  value: ChatSearch
  hasDocuments: boolean
  onChange: (patch: ChatSearch) => void
}) {
  const k = value.k ?? DEFAULT_SEARCH_K
  const strict = hasDocuments && value.strict !== false

  return (
    <div className="space-y-2">
      <label className="flex items-center justify-between gap-2">
        <span>Сколько отрывков</span>
        <select
          value={k}
          onChange={(event) => onChange({ k: Number(event.target.value) })}
          className="min-h-11 rounded-control border border-rule-strong bg-sheet px-1.5 text-[16px] text-ink outline-none focus:border-ink md:min-h-8 md:text-[13px]"
        >
          {K_OPTIONS.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>

      <label className="flex items-center justify-between gap-2">
        <span>Запас для отбора</span>
        <select
          value={value.candidates ?? ''}
          onChange={(event) =>
            onChange({ candidates: event.target.value ? Number(event.target.value) : undefined })
          }
          className="min-h-11 rounded-control border border-rule-strong bg-sheet px-1.5 text-[16px] text-ink outline-none focus:border-ink md:min-h-8 md:text-[13px]"
        >
          <option value="">обычный</option>
          {CANDIDATE_OPTIONS.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>

      <label className="flex items-center justify-between gap-2">
        <span>Не больше с документа</span>
        <select
          value={value.max_per_document ?? ''}
          onChange={(event) =>
            onChange({
              max_per_document: event.target.value ? Number(event.target.value) : undefined,
            })
          }
          className="min-h-11 rounded-control border border-rule-strong bg-sheet px-1.5 text-[16px] text-ink outline-none focus:border-ink md:min-h-8 md:text-[13px]"
        >
          <option value="">без ограничения</option>
          {PER_DOCUMENT_OPTIONS.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>

      <label className="flex items-start gap-2 border-t border-rule pt-2">
        <input
          type="checkbox"
          checked={strict}
          disabled={!hasDocuments}
          onChange={(event) => onChange({ strict: event.target.checked ? undefined : false })}
          className="mt-0.5 size-4 rounded-[2px] accent-ink"
        />
        <span className={hasDocuments ? 'text-ink-soft' : 'text-ink-faint'}>
          Только по выбранным документам
        </span>
      </label>
    </div>
  )
}
