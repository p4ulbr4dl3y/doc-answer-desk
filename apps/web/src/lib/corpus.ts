/**
 * The corpus filter vocabulary: tokens, labels, links and the server's counts.
 *
 * Counting and filtering are the server's job (ADR-0065): `GET /documents` narrows by
 * `origin` and `attrs` before the cursor and answers with `facets` over the set behind the
 * query. This module only turns those tokens into Russian, and chips into wire values.
 * Everything here is pure, so the screen only renders.
 */

import type { AttrFacet, DocumentsResponse } from '@/api/types'
import { daysBetween, formatDay } from './format'
import { ORIGIN_TOKENS, PROVENANCE_ATTRS as PIPELINE_ATTRS } from './wire'

/**
 * The tokens the wire uses for how bytes entered the index, in display order.
 *
 * `ORIGIN_TOKENS` is the server's list (`services.policy`), generated into
 * `lib/wire.ts`; it already ends with `unknown`, the bucket an origin-less document
 * falls into (ADR-0065). Restating it here meant a new token reached the server, the
 * facets and the wire while the filter row stayed silent about it (ADR-0077).
 */
export const ORIGINS = ORIGIN_TOKENS
export type Origin = (typeof ORIGINS)[number]

/**
 * `origin` is empty on everything indexed before the pipeline recorded provenance, and the
 * wire is free to add a token. A row with no origin is still a bucket: a filter that drops
 * it silently would hide most of the list behind one click.
 */
export const UNKNOWN_ORIGIN = 'unknown'
export type OriginKey = Origin | typeof UNKNOWN_ORIGIN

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
 * Keys the OCR plugins write into `Document.attrs` as provenance. The server strips them
 * from a row and never counts them into a facet (ADR-0065), so this list exists only to
 * refuse a hand-written link that still names one: the screen must not ask for a chip it
 * would not draw.
 *
 * The set is the server's `PROVENANCE_ATTRS`, generated into `lib/wire.ts`: the
 * plugin that writes a new key would otherwise be able to filter by a chip this screen
 * hides. `PIPELINE_ATTRS` is a tuple, so the lookup is a `Set` built once.
 */
const PROVENANCE_ATTRS = new Set<string>(PIPELINE_ATTRS)

/** The tags on one row. `attrs` already arrives without provenance, so this is a copy. */
export function readerTags(attrs: Record<string, string> | undefined): Tag[] {
  return Object.entries(attrs ?? {}).map(([key, value]) => ({ key, value }))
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

/**
 * The wire form of a tag: `key=value`, split by the server on the first `=`. No escaping
 * here — the HTTP client encodes the whole pair, so a value may hold `=`, `,` or a space.
 */
export function tagParam(tag: Tag): string {
  return `${tag.key}=${tag.value}`
}

/** The two query parameters the chips turn into; an empty list is an absent filter. */
export function filterParams(filters: CorpusFilters): {
  origins: readonly string[] | undefined
  attrs: readonly string[] | undefined
} {
  return {
    origins: filters.origins.length > 0 ? filters.origins : undefined,
    attrs: filters.tags.length > 0 ? filters.tags.map(tagParam) : undefined,
  }
}

export function isFiltering(filters: CorpusFilters): boolean {
  return filters.origins.length > 0 || filters.tags.length > 0
}

export type Facet<T> = T & { count: number }

/**
 * Origin chips, counted by the server over the whole corpus behind the query. Only origins
 * that exist appear, and an unrecorded or future token is one bucket: a filter that dropped
 * it silently would hide most of the corpus behind one click.
 */
export function originFacets(page: DocumentsResponse | undefined): Facet<{ origin: OriginKey }>[] {
  return (page?.facets.origins ?? []).map((facet) => ({
    origin: originKey(facet.origin),
    count: facet.count,
  }))
}

/**
 * Tag chips, most used first, exactly as the server counted them. The wire already carries
 * the count, so nothing here is derived from a page the reader may not have loaded.
 */
export function tagFacets(page: DocumentsResponse | undefined): Facet<Tag>[] {
  return (page?.facets.attrs ?? []).map((facet: AttrFacet) => ({
    key: facet.key,
    value: facet.value,
    count: facet.count,
  }))
}

/**
 * The heading the OCR read in a document nobody has named, or '' when there is none to offer.
 *
 * A heading is what the page says, not what the document is called: the name is the one a
 * person typed, else the file (ADR-0091). Until someone names the document the heading is
 * printed beside the name and can be adopted; a typed name ends the offer, including one
 * equal to the heading. The rule is the server's (`ocrrag_core.titles.heading_offer`) —
 * a bulk adoption reads the heading there, so this only decides what to print.
 */
export function headingOffer(doc: {
  title?: string | undefined
  title_source?: string | undefined
  heading?: string | undefined
  display_name?: string | undefined
}): string {
  if (doc.title_source === 'uploader' && doc.title?.trim()) return ''
  const heading = (doc.heading || doc.title || '').trim()
  // A document with no file is already called by its heading: nothing new to print.
  return heading === doc.display_name?.trim() ? '' : heading
}

/**
 * The day a document entered the index, as a row prints it under «Сначала новые».
 *
 * A day, not a clock: the list is ordered by the moment, but the reader looks for "what
 * came in this week", and a column of minutes would only make every row different. The two
 * freshest days are words, because the document somebody just uploaded is the one this
 * order exists to find. No date is no label: the server sends `null` for a row it never
 * stored, and a guessed day would be a number nobody confirmed.
 */
export function addedLabel(value: string | null | undefined, now = new Date()): string {
  if (!value) return ''
  const added = new Date(value)
  if (Number.isNaN(added.getTime())) return ''
  const days = daysBetween(added, now)
  // A clock that runs behind the server's must not print a document as "from tomorrow".
  if (days <= 0) return 'сегодня'
  if (days === 1) return 'вчера'
  return formatDay(added, now)
}
