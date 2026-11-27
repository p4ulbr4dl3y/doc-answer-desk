import { useMemo, useState } from 'react'

import { Icon } from '@/components/icons'
import { Button } from '@/components/ui'
import { chipClass } from '@/lib/chip'
import { hasTag, tagLabel } from '@/lib/corpus'
import type { Facet, Tag } from '@/lib/corpus'

/** How many tag chips stand open before the rest are counted behind one word. */
const VISIBLE_TAGS = 6

/**
 * The filter bar of the corpus: the tags documents carry.
 *
 * On a phone the bar is a door, not a wall: chips stacked into many rows pushed the list
 * itself below the fold. The count on the door says how many filters are on, so a narrowed
 * list never looks like a short one.
 */
export function FacetBar({
  tags,
  tagOptions,
  filtering,
  onTag,
  onClear,
}: {
  tags: readonly Tag[]
  tagOptions: readonly Facet<Tag>[]
  filtering: boolean
  onTag: (tag: Tag) => void
  onClear: () => void
}) {
  const [open, setOpen] = useState(false)
  // The chip list is a sample until the reader asks for the whole vocabulary.
  const [allTags, setAllTags] = useState(false)
  const active = tags.length
  const visibleTags = useMemo(() => {
    if (allTags) return tagOptions
    const shown = tagOptions.slice(0, VISIBLE_TAGS)
    // A filter that is on stays on screen even when its count pushed it out of the sample:
    // a narrowed list whose chip cannot be found cannot be unnarrowed.
    const kept = tagOptions.filter(
      (facet) =>
        hasTag(tags, facet) &&
        !shown.some((item) => item.key === facet.key && item.value === facet.value),
    )
    return [...shown, ...kept]
  }, [allTags, tagOptions, tags])
  const hiddenTags = tagOptions.length - visibleTags.length

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1 md:hidden">
        <Button
          variant="ghost"
          size="sm"
          className="-ml-2"
          aria-expanded={open}
          aria-controls="facet-chips"
          onClick={() => setOpen((prev) => !prev)}
        >
          Фильтры{active > 0 ? ` · ${active}` : ''}
          <Icon
            name="chevronDown"
            className={`size-3 transition-transform duration-150 ease-out-quick ${
              open ? 'rotate-180' : ''
            }`}
          />
        </Button>
        {filtering ? (
          <Button variant="ghost" size="sm" className="ml-auto" onClick={onClear}>
            Сбросить
          </Button>
        ) : null}
      </div>

      <div
        id="facet-chips"
        role="group"
        aria-label="Фильтры"
        className={`${open ? 'flex' : 'hidden'} flex-wrap items-center gap-1.5 md:flex`}
      >
        {visibleTags.map((facet) => {
          const on = hasTag(tags, facet)
          return (
            <button
              key={`${facet.key}=${facet.value}`}
              type="button"
              aria-pressed={on}
              onClick={() => onTag(facet)}
              className={chipClass(on, 'max-w-full text-left')}
            >
              <span className="min-w-0 break-words">{tagLabel(facet)}</span>
              <FacetCount count={facet.count} on={on} />
            </button>
          )
        })}
        {/* A hidden filter is not a hidden door: the rest are counted, and one tap opens
            them. A corpus with forty collections must not be a wall of chips; the six that
            carry the most documents say what the corpus is made of. */}
        {hiddenTags > 0 ? (
          <Button variant="ghost" size="sm" onClick={() => setAllTags(true)}>
            Ещё {hiddenTags}
          </Button>
        ) : null}
        {filtering ? (
          <Button variant="ghost" size="sm" className="max-md:hidden" onClick={onClear}>
            Сбросить фильтры
          </Button>
        ) : null}
      </div>
    </div>
  )
}

/**
 * The count is part of the chip but not of its word: mono, quiet, one step back.
 *
 * It is always printed. The number used to disappear while the server still had pages,
 * because a count over one loaded page is not a count of the corpus; the server now counts
 * the whole set (ADR-0065), so hiding it would hide the one thing a chip promises.
 */
function FacetCount({ count, on }: { count: number; on: boolean }) {
  return (
    <span className={`numeric ml-1.5 shrink-0 font-mono ${on ? 'text-sheet/70' : 'text-ink-faint'}`}>
      {count}
    </span>
  )
}
