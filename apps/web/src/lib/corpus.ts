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

/**
 * `origin` is empty on everything indexed before the pipeline recorded provenance, and the
 * wire is free to add a token. A row with no origin is still a bucket: a filter that drops
 * it silently would hide most of the list behind one click.
 */
export const UNKNOWN_ORIGIN = 'unknown'
export type OriginKey = Origin | typeof UNKNOWN_ORIGIN

const ORIGIN_KEYS: OriginKey[] = [...ORIGINS, UNKNOWN_ORIGIN]

export function originKey(origin: string): OriginKey {
  return ORIGINS.includes(origin as Origin) ? (origin as Origin) : UNKNOWN_ORIGIN
}

const ORIGIN_LABELS: Record<OriginKey, string> = {
  upload: 'Загруженные',
  connector: 'Из источников',
  path: 'С диска',
  unknown: 'Без источника',
}

/** A storage value a reader never sees: an unknown one becomes a neutral word. */
export function originLabel(origin: string): string {
  return ORIGIN_LABELS[originKey(origin)]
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
  origins: OriginKey[]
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

/**
 * The keys the surface has a word for. A tag key is written by the ingest, so the fallback
 * is the key itself: a corpus that carries a key this list has never seen prints it as it
 * arrived rather than inventing a translation for somebody else's vocabulary.
 */
const TAG_KEY_NAMES: Record<string, string> = {
  collection: 'Коллекция',
  year: 'Год',
  kind: 'Тип',
  type: 'Тип',
  org: 'Организация',
  organization: 'Организация',
  department: 'Отдел',
  project: 'Проект',
  author: 'Автор',
  customer: 'Заказчик',
  counterparty: 'Контрагент',
}

/** The key as a reader reads it: a Russian word where there is one, the raw key otherwise. */
export function tagName(tag: Tag): string {
  return TAG_KEY_NAMES[tag.key.toLowerCase()] ?? tag.key
}

/**
 * A chip says what it filters by, in the page's language: `collection: 2026` was the wire
 * talking to the reader, and it was the one line of English on a Russian screen. Two keys
 * with one value (`year` and `collection` are both `2025`) keep their names, so the words
 * still tell them apart.
 */
export function tagLabel(tag: Tag): string {
  return tag.value ? `${tagName(tag)}: ${tag.value}` : tagName(tag)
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

export function toggleOrigin(origins: readonly OriginKey[], origin: OriginKey): OriginKey[] {
  return origins.includes(origin) ? origins.filter((item) => item !== origin) : [...origins, origin]
}

/** Every named tag must match: two chips mean "both", not "either". */
export function matchesFilters(document: DocumentInfo, filters: CorpusFilters): boolean {
  if (filters.origins.length > 0 && !filters.origins.includes(originKey(document.origin))) {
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
export function originFacets(documents: readonly DocumentInfo[]): Facet<{ origin: OriginKey }>[] {
  const counts = new Map<OriginKey, number>()
  for (const document of documents) {
    const key = originKey(document.origin)
    counts.set(key, (counts.get(key) ?? 0) + 1)
  }
  return ORIGIN_KEYS.filter((key) => counts.has(key)).map((origin) => ({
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
