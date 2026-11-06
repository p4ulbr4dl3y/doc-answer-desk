import { useMemo, useState } from 'react'

import { Button } from '@/components/ui'
import { chipClass } from '@/lib/chip'
import { hasTag, originLabel, tagLabel } from '@/lib/corpus'
import type { Facet, OriginKey, Tag } from '@/lib/corpus'

/** How many tag chips stand open before the rest are counted behind one word. */
const VISIBLE_TAGS = 6

/**
 * The filter bar of the corpus: what the list came from, and what it is tagged with.
 *
 * Two axes, not one: an origin is a fact about how the bytes arrived (a bucket every
 * document has), a tag is a key somebody wrote on the document (a bucket most documents
 * do not have). They were eleven identical chips in one run, and the reader could not tell
 * which of them would empty the list.
 *
 * On a phone the bar is a door, not a wall: eleven chips stacked into eight rows pushed the
 * list itself below the fold. The count on the door says how many filters are on, so a
 * narrowed list never looks like a short one.
 */
export function FacetBar({
  origins,
  tags,
  originOptions,
  tagOptions,
  filtering,
  onOrigin,
  onTag,
  onClear,
}: {
  origins: readonly OriginKey[]
  tags: readonly Tag[]
  originOptions: readonly Facet<{ origin: OriginKey }>[]
  tagOptions: readonly Facet<Tag>[]
  filtering: boolean
  onOrigin: (origin: OriginKey) => void
  onTag: (tag: Tag) => void
  onClear: () => void
}) {
  const [open, setOpen] = useState(false)
  // The chip list is a sample until the reader asks for the whole vocabulary.
  const [allTags, setAllTags] = useState(false)
  const active = origins.length + tags.length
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
          <svg
            viewBox="0 0 12 8"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className={`size-2.5 transition-transform duration-150 ease-out-quick ${
              open ? 'rotate-180' : ''
            }`}
          >
            <path d="M1 1.5 6 6.5l5-5" />
          </svg>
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
        {originOptions.map((facet) => {
          const on = origins.includes(facet.origin)
          return (
            <button
              key={facet.origin}
              type="button"
              aria-pressed={on}
              onClick={() => onOrigin(facet.origin)}
              className={chipClass(on)}
            >
              {originLabel(facet.origin)}
              <FacetCount count={facet.count} on={on} />
            </button>
          )
        })}
        {/* The tag axis is named once, where it starts: a reader who does not know what a
            tag is still sees that the chips after this word are a different kind of thing. */}
        {tagOptions.length > 0 ? <span className="rule-label">Теги</span> : null}
        {visibleTags.map((facet) => {
          const on = hasTag(tags, facet)
          return (
            <button
              key={`${facet.key}=${facet.value}`}
              type="button"
              aria-pressed={on}
              onClick={() => onTag(facet)}
              className={chipClass(on)}
            >
              {tagLabel(facet)}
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
    <span className={`numeric ml-1.5 font-mono ${on ? 'text-sheet/70' : 'text-ink-faint'}`}>
      {count}
    </span>
  )
}
