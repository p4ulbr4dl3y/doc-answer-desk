import { Select } from '@/components/select'
import { CORPUS_QUERY_SORTS, CORPUS_SORTS } from '@/lib/search'
import type { CorpusSortOption } from '@/lib/search'

/** Each order is named by what stands first, so no option needs a direction arrow. */
const SORTS: Record<CorpusSortOption, string> = {
  added: 'Сначала новые',
  title: 'По названию',
  relevance: 'По релевантности',
}

/**
 * What the list is asked: a name to find, and the order to read it in.
 *
 * The controls share a row when there is room; the smallest phones wrap them so the search
 * field keeps enough width to show what it searches.
 *
 * The order is offered only while there is something to order: a control that cannot change
 * the list is noise. The search field stays - on an empty list it is still the place a
 * reader types before deciding the corpus has nothing.
 */
export function CorpusControls({
  query,
  onQuery,
  sort,
  onSort,
  orderable,
}: {
  query: string
  onQuery: (value: string) => void
  sort: CorpusSortOption
  onSort: (value: CorpusSortOption) => void
  orderable: boolean
}) {
  const keys = query.trim().length > 0 ? CORPUS_QUERY_SORTS : CORPUS_SORTS
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="min-w-0 flex-1 basis-40">
        <span className="sr-only">Найти документ</span>
        <input
          type="search"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          placeholder="Название или файл"
          className="field"
        />
      </label>
      {orderable ? (
        <Select
          value={sort}
          onChange={(value) => onSort(value as CorpusSortOption)}
          label="Сортировка"
          align="end"
          className="min-w-36 shrink-0"
          options={keys.map((key) => ({ value: key, label: SORTS[key] }))}
        />
      ) : null}
    </div>
  )
}
