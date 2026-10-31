/** Presentation of ids, pages and timestamps; no data fetching and no policy. */

export function shortId(id: string, head = 8): string {
  return id.length <= head ? id : `${id.slice(0, head)}…`
}

/**
 * Pages are zero-based on the wire and one-based for people, like every page number they
 * have ever seen. A chunk can span pages, so the label is a range when it does.
 */
export function pageLabel(pageFrom: number, pageTo: number): string {
  if (pageFrom === pageTo) return `стр. ${pageFrom + 1}`
  return `стр. ${pageFrom + 1}–${pageTo + 1}`
}

/** A page window is a range for people even when it is a single page. */
export function pagesLabel(pageFrom: number, pageTo: number): string {
  if (pageFrom === pageTo) {
    return `${pageFrom + 1} ${plural(pageFrom + 1, 'страница', 'страницы', 'страниц')}`
  }
  return `стр. ${pageFrom + 1}–${pageTo + 1}`
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(date)
}

/** "18:42" for a message timestamp: the date is already in the dialogue header. */
export function formatTime(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('ru-RU', { timeStyle: 'short' }).format(date)
}

export function plural(count: number, one: string, few: string, many: string): string {
  const mod10 = count % 10
  const mod100 = count % 100
  if (mod10 === 1 && mod100 !== 11) return one
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few
  return many
}

export function chunksLabel(count: number): string {
  return `${count} ${plural(count, 'фрагмент', 'фрагмента', 'фрагментов')}`
}

export function documentsLabel(count: number): string {
  return `${count} ${plural(count, 'документ', 'документа', 'документов')}`
}

export function jobStateLabel(state: string): string {
  switch (state) {
    case 'queued':
      return 'в очереди'
    case 'running':
      return 'идёт'
    case 'done':
      return 'готово'
    case 'failed':
      return 'ошибка'
    default:
      return state
  }
}

/**
 * Connector names are machine names: `ecology__mnr-gov-ru__1-26-63c1f480`, sometimes with
 * percent- or byte-encoded Cyrillic. A reader needs "Экология · № 1-26", and the raw name
 * belongs in the details, not in the heading.
 */

const CATEGORY_LABELS: Record<string, string> = {
  ecology: 'Экология',
  education: 'Образование',
  finance: 'Финансы',
  health: 'Здравоохранение',
  hr: 'Кадры',
  law: 'Право',
  procurement: 'Закупки',
  regulations: 'Нормативные акты',
  reports: 'Отчёты',
  science: 'Наука',
  social: 'Социальная сфера',
  sport: 'Спорт',
  transport: 'Транспорт',
  construction: 'Строительство',
  culture: 'Культура',
}

export type SourceInfo = {
  /** Ready for a heading: "Экология · № 1-26". */
  title: string
  /** Category key as the connector spells it, for grouping. */
  category: string
  categoryLabel: string
  /** The raw connector name, for a details row. */
  file: string
}

const SOURCE_FILE = /\.(jsonl|pdf|txt|md|docx?|rtf)$/i
const BYTE_SLUG = /^(?:[0-9A-Fa-f]{2}-)+[0-9A-Fa-f]{1,2}$/
const HASH_TAIL = /-[0-9a-f]{6,12}$/i

/** Control characters mean "a file name never looked like this", not "hide it". */
function hasControl(text: string): boolean {
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0
    if (code < 0x20 || (code >= 0x7f && code <= 0x9f)) return true
  }
  return false
}

function withoutControl(text: string): string {
  let result = ''
  for (const char of text) {
    const code = char.codePointAt(0) ?? 0
    result += code < 0x20 || (code >= 0x7f && code <= 0x9f) ? ' ' : char
  }
  return result
}

/** The corpus encodes Russian file names as `D0-9A-D0-B0…`, cut to forty characters. */
function decodeByteSlug(slug: string): string | null {
  if (!BYTE_SLUG.test(slug)) return null
  const tokens = slug.split('-')
  const cut = tokens.some((token) => token.length !== 2)
  const bytes = tokens
    .filter((token) => token.length === 2)
    .map((token) => Number.parseInt(token, 16))
  try {
    const text = new TextDecoder('utf-8', { fatal: false })
      .decode(new Uint8Array(bytes))
      .replaceAll('\uFFFD', '')
      .trim()
    // `12-20-a7c5f6a2` looks like hex pairs but is just an act number and a hash; a real
    // byte-encoded name decodes to Cyrillic, never to control characters.
    if (!text || !/[\u0400-\u04FF]/u.test(text)) return null
    if (hasControl(text)) return null
    return cut ? `${text}…` : text
  } catch {
    return null
  }
}

function decodeSlug(slug: string): string {
  const bytes = decodeByteSlug(slug)
  if (bytes) return bytes
  try {
    return decodeURIComponent(slug)
  } catch {
    return slug
  }
}

function humanize(slug: string): string {
  // The connector appends a content hash; it is not part of the name.
  const decoded = withoutControl(decodeSlug(slug.replace(HASH_TAIL, '')).replace(HASH_TAIL, ''))
  const spaced = decoded.replaceAll('_', ' ').replace(/\s+/g, ' ').trim()
  if (!spaced) return ''
  // "1-26", "2026-04": an act or a period, not a word sequence.
  if (/^[\d\s./-]+$/.test(spaced)) return `№ ${spaced}`
  const words = spaced.replace(/([^\W\d])-([^\W\d])/gu, '$1 $2')
  return words.charAt(0).toLocaleUpperCase('ru-RU') + words.slice(1)
}

/**
 * A file name that is only spaces-encoded noise (`20-20-20-20-…`) says nothing. The host
 * from the connector name at least tells a reader where the document came from.
 */
function isMangledSlug(slug: string): boolean {
  const decoded = decodeSlug(slug.replace(HASH_TAIL, ''))
  return !/\p{L}/u.test(decoded) && /-20-/.test(decoded)
}

function hostLabel(host: string): string {
  return host.replace(/^www[.-]/i, '').replaceAll('-', '.')
}

export function sourceInfo(source: string, documentId: string): SourceInfo {
  const file = source.split(/[\\/]/).pop() ?? source
  if (!file) {
    return { title: `Документ ${shortId(documentId)}`, category: '', categoryLabel: '', file }
  }
  const stem = file.replace(SOURCE_FILE, '')
  const parts = stem.split('__')
  if (parts.length >= 2) {
    const category = (parts[0] ?? '').trim()
    // The connector names are `category__host__slug`; a two-part name has no host.
    const slug = parts.length >= 3 ? parts.slice(2).join('__') : (parts[1] ?? '')
    const categoryLabel =
      CATEGORY_LABELS[category] ??
      (category ? category.charAt(0).toLocaleUpperCase('ru-RU') + category.slice(1) : '')
    const host = parts.length >= 3 ? hostLabel(parts[1] ?? '') : ''
    const name = isMangledSlug(slug) && host ? host : humanize(slug)
    return {
      title: name
        ? `${categoryLabel} · ${name}`
        : categoryLabel || `Документ ${shortId(documentId)}`,
      category,
      categoryLabel,
      file,
    }
  }
  const name = humanize(stem)
  return {
    title: name || `Документ ${shortId(documentId)}`,
    category: '',
    categoryLabel: '',
    file,
  }
}

export function documentTitle(source: string, documentId: string): string {
  return sourceInfo(source, documentId).title
}

/**
 * The first line that names the document: OCR keeps the heading on the first page, and it
 * says what the act is about much better than a file name. The line must *start* with the
 * document word - "Директор Департамента государственной политики" contains one, but is
 * part of the approval block, not a title.
 */
const TITLE_START =
  /^(акт|приказ|постановлени|договор|положени|инструкци|правил|указ|распоряжени|регламент|конституци|закон|памятк|политик|отч[её]т|обзор|план|лицензи|соглашени|устав|методик)/iu

export function headingFromText(text: string): string | null {
  for (const raw of text.split('\n').slice(0, 40)) {
    const line = raw
      .replace(/<[^>]*>/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
    if (line.length < 8 || line.length > 140) continue
    if (!TITLE_START.test(line)) continue
    return line
  }
  return null
}
