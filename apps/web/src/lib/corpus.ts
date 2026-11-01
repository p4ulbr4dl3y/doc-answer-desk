/**
 * Facets over one loaded corpus page: filter, count and label, without fetching.
 *
 * `GET /documents` already carries `origin` and `attrs`, and a normal corpus fits in a few
 * pages, so the screen narrows what it has instead of asking the server for an aggregate it
 * cannot filter by yet. Everything here is pure, so the screen only renders.
 */

import type { DocumentInfo } from '@/api/types'

/** The tokens the wire uses for how bytes entered the index, in display order. */
export const ORIGINS = ['upload', 'connector', 'path'] as const
export type Origin = (typeof ORIGINS)[number]

const ORIGIN_LABELS: Record<Origin, string> = {
  upload: 'Загруженные',
  connector: 'Из источников',
  path: 'С диска',
}

/** A storage value a reader never sees: an unknown one becomes a neutral word. */
export function originLabel(origin: string): string {
  return ORIGIN_LABELS[origin as Origin] ?? 'Другие'
}

/** One tag is a key and a value; both are shown, because the key says what it means. */
export type Tag = {
  key: string
  value: string
}

/**
 * Keys the OCR plugins write into `Document.attrs` as provenance: which engine ran, at
 * what resolution, and how many blocks the parser repaired. They describe the pipeline,
 * not the document, so they never become a chip a reader can filter by.
 *
 * The contract calls `attrs` reader tags; until the plugins stop writing provenance there,
 * this set is the one place the reader surface says no.
 */
const PROVENANCE_ATTRS = new Set([
  'ocr',
  'mode',
  'dpi',
  'size',
  'recovered_blocks',
  'dropped_blocks',
  'extra_forks',
  'unknown_labels',
])

/** The tags a reader may see: everything in `attrs` except pipeline provenance. */
export function readerTags(attrs: Record<string, string> | undefined): Tag[] {
  return Object.entries(attrs ?? {})
    .filter(([key]) => !PROVENANCE_ATTRS.has(key))
    .map(([key, value]) => ({ key, value }))
}

export type CorpusFilters = {
  origins: Origin[]
  tags: Tag[]
}

export const NO_FILTERS: CorpusFilters = { origins: [], tags: [] }

/** A tag in a link: `collection=2026`. Both halves are escaped, so a value may hold `,`. */
export function encodeTag(tag: Tag): string {
  return `${encodeURIComponent(tag.key)}=${encodeURIComponent(tag.value)}`
}

function decode(part: string): string {
  try {
    return decodeURIComponent(part).trim()
  } catch {
    // A hand-edited link may hold a stray `%`: it is not a tag, not a crash.
    return ''
  }
}

export function parseTag(raw: string): Tag | null {
  const cut = raw.indexOf('=')
  if (cut < 0) return null
  const key = decode(raw.slice(0, cut))
  // A link made before the surface hid provenance must not filter by a chip nobody sees.
  if (!key || PROVENANCE_ATTRS.has(key)) return null
  return { key, value: decode(raw.slice(cut + 1)) }
}

export function tagLabel(tag: Tag): string {
  return tag.value ? `${tag.key}: ${tag.value}` : tag.key
}

export function sameTag(left: Tag, right: Tag): boolean {
  return left.key === right.key && left.value === right.value
}

export function hasTag(tags: readonly Tag[], tag: Tag): boolean {
  return tags.some((item) => sameTag(item, tag))
}

/** Click a chip: the same tag again removes it, a new one narrows further ("и"). */
export function toggleTag(tags: readonly Tag[], tag: Tag): Tag[] {
  return hasTag(tags, tag) ? tags.filter((item) => !sameTag(item, tag)) : [...tags, tag]
}

export function toggleOrigin(origins: readonly Origin[], origin: Origin): Origin[] {
  return origins.includes(origin) ? origins.filter((item) => item !== origin) : [...origins, origin]
}

/** Every named tag must match: two chips mean "both", not "either". */
export function matchesFilters(document: DocumentInfo, filters: CorpusFilters): boolean {
  if (filters.origins.length > 0 && !filters.origins.includes(document.origin as Origin)) {
    return false
  }
  const attrs = document.attrs ?? {}
  return filters.tags.every((tag) => attrs[tag.key] === tag.value)
}

export function filterDocuments(
  documents: readonly DocumentInfo[],
  filters: CorpusFilters,
): DocumentInfo[] {
  return documents.filter((document) => matchesFilters(document, filters))
}

export function isFiltering(filters: CorpusFilters): boolean {
  return filters.origins.length > 0 || filters.tags.length > 0
}

export type Facet<T> = T & { count: number }

/** Only origins that exist, with how many documents each would leave. */
export function originFacets(documents: readonly DocumentInfo[]): Facet<{ origin: Origin }>[] {
  const counts = new Map<Origin, number>()
  for (const document of documents) {
    const origin = document.origin as Origin
    if (!ORIGINS.includes(origin)) continue
    counts.set(origin, (counts.get(origin) ?? 0) + 1)
  }
  return ORIGINS.filter((origin) => counts.has(origin)).map((origin) => ({
    origin,
    count: counts.get(origin) ?? 0,
  }))
}

/**
 * Tag chips from the loaded rows, most used first. An empty value is a real tag - it says
 * the key has no value - so it is kept and rendered as just the key.
 */
export function tagFacets(documents: readonly DocumentInfo[]): Facet<Tag>[] {
  const counts = new Map<string, { tag: Tag; count: number }>()
  for (const document of documents) {
    for (const tag of readerTags(document.attrs)) {
      const encoded = `${tag.key}=${tag.value}`
      const known = counts.get(encoded)
      if (known) known.count += 1
      else counts.set(encoded, { tag, count: 1 })
    }
  }
  return [...counts.values()]
    .sort((left, right) => right.count - left.count || left.tag.key.localeCompare(right.tag.key))
    .map(({ tag, count }) => ({ ...tag, count }))
}
