/** What the uploader accepts before a byte reaches the server. */

import { formatBytes } from './format'
import { BOUNDS, UPLOAD_MEDIA_TYPES } from './wire'

// Both are the server's: `MAX_UPLOAD_BYTES` and `UPLOAD_MEDIA_TYPES` from `lib-storage`,
// generated into `lib/wire.ts`. A client list that is wider than the server's offers a
// file the API refuses; narrower, and a supported format is never offered at all (ADR-0077).
export const MAX_UPLOAD_BYTES = BOUNDS.maxUploadBytes
export const UPLOAD_MIME_TYPES = UPLOAD_MEDIA_TYPES

type UploadType = (typeof UPLOAD_MEDIA_TYPES)[number]

/**
 * Each format the server takes: the suffixes a file of it carries, and what a person calls
 * it. Keyed by the generated list, so a format the server gains does not compile until it
 * has both — the picker, the check and every sentence about formats read this one table.
 */
const FORMATS: Record<UploadType, { suffixes: readonly string[]; word: string }> = {
  'application/pdf': { suffixes: ['.pdf'], word: 'PDF' },
  'image/png': { suffixes: ['.png'], word: 'изображения' },
  'image/jpeg': { suffixes: ['.jpg', '.jpeg'], word: 'изображения' },
  'image/webp': { suffixes: ['.webp'], word: 'изображения' },
  'image/tiff': { suffixes: ['.tif', '.tiff'], word: 'изображения' },
  'image/bmp': { suffixes: ['.bmp'], word: 'изображения' },
  'image/gif': { suffixes: ['.gif'], word: 'изображения' },
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': {
    suffixes: ['.docx'],
    word: 'Word',
  },
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': {
    suffixes: ['.xlsx'],
    word: 'Excel',
  },
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': {
    suffixes: ['.pptx'],
    word: 'PowerPoint',
  },
  'text/csv': { suffixes: ['.csv'], word: 'CSV' },
  'text/markdown': { suffixes: ['.md', '.markdown'], word: 'Markdown' },
  'text/html': { suffixes: ['.html', '.htm'], word: 'HTML' },
  'text/plain': { suffixes: ['.txt'], word: 'текст' },
}
const SUFFIXES = UPLOAD_MEDIA_TYPES.flatMap((type) => FORMATS[type].suffixes)

/** The file picker's `accept`: every type and every suffix, so the dialog hides the rest. */
export const UPLOAD_ACCEPT = UPLOAD_MEDIA_TYPES.flatMap((type) => [
  type,
  ...FORMATS[type].suffixes,
]).join(',')

/**
 * The formats in a reader's words: «PDF, изображения, Word, … и текст».
 *
 * Seven kinds of image are one word, and the list is built from what the server takes: the
 * screen used to say «PDF, PNG или JPEG» while the picker offered fourteen formats, so a
 * person holding a Word file was told, in writing, not to try.
 */
export function uploadFormats(): string {
  const words = [...new Set(UPLOAD_MEDIA_TYPES.map((type) => FORMATS[type].word))]
  const last = words.pop()
  return words.length > 0 ? `${words.join(', ')} и ${last}` : (last ?? '')
}

/**
 * One row of "to be added", whichever way it came in.
 *
 * A file from this computer and a file the connector already holds are the same decision
 * for the reader — which documents, under which names — so they wait in one list and leave
 * it on one button (ADR-0090). What differs is only the transport: bytes for one, an
 * address for the other.
 */
export type FileDraft = {
  kind: 'file'
  id: string
  file: File
  title: string
  error: string | null
}

export type SourceDraft = {
  kind: 'source'
  id: string
  /** The connector's address: what the server is asked to read. */
  uri: string
  /** How the folder list named the row: a title the index has, else the file name. */
  label: string
  title: string
  error: string | null
}

export type UploadDraft = FileDraft | SourceDraft

export function fileDrafts(drafts: readonly UploadDraft[]): FileDraft[] {
  return drafts.filter((draft): draft is FileDraft => draft.kind === 'file')
}

export function sourceDrafts(drafts: readonly UploadDraft[]): SourceDraft[] {
  return drafts.filter((draft): draft is SourceDraft => draft.kind === 'source')
}

/** The name a row is spoken by: the file's own, or the one the folder list gave it. */
export function draftName(draft: UploadDraft): string {
  return draft.kind === 'file' ? draft.file.name : draft.label
}

/**
 * Whether the server could take this file, by its type or — failing that — its suffix.
 *
 * The browser's type is the operating system's opinion: Windows calls a `.csv` an Excel
 * sheet and gives a `.md` no type at all. The server decides by the bytes with the name as
 * a hint, so a known suffix is enough to let the file through to the judge that counts.
 */
export function isAllowedUpload(file: File): boolean {
  if ((UPLOAD_MIME_TYPES as readonly string[]).includes(file.type)) return true
  const name = file.name.toLowerCase()
  return SUFFIXES.some((suffix) => name.endsWith(suffix))
}

/** Why a file did not make the list: the two reasons call for different next steps. */
export type Refusal = { name: string; why: 'format' | 'size' }

/** What to say about the files that were not taken, one sentence per reason. */
export function refusalNote(refused: readonly Refusal[]): string | null {
  const names = (why: Refusal['why']) =>
    refused.filter((each) => each.why === why).map((each) => each.name)
  const format = names('format')
  const size = names('size')
  const parts = [
    format.length > 0
      ? `Формат не подходит: ${format.join(', ')}. Подойдут ${uploadFormats()}.`
      : '',
    size.length > 0 ? `Больше ${formatBytes(MAX_UPLOAD_BYTES)}: ${size.join(', ')}.` : '',
  ].filter(Boolean)
  return parts.length > 0 ? parts.join(' ') : null
}

export function uploadDraft(file: File): FileDraft {
  return {
    kind: 'file',
    id: `${file.name}:${file.size}:${file.lastModified}`,
    file,
    title: '',
    error: null,
  }
}

/**
 * Add files to the queue without losing what is already there. A file with the same name,
 * size and timestamp is the same file; a second copy would only queue the same OCR twice.
 */
export function addUploads(
  current: readonly UploadDraft[],
  files: readonly File[],
): { drafts: UploadDraft[]; rejected: Refusal[] } {
  const known = new Set(current.map((draft) => draft.id))
  const drafts: UploadDraft[] = []
  const rejected: Refusal[] = []
  for (const file of files) {
    if (!isAllowedUpload(file) || file.size > MAX_UPLOAD_BYTES) {
      rejected.push({ name: file.name, why: isAllowedUpload(file) ? 'size' : 'format' })
      continue
    }
    const draft = uploadDraft(file)
    if (known.has(draft.id)) continue
    known.add(draft.id)
    drafts.push(draft)
  }
  return { drafts: [...current, ...drafts], rejected }
}

/**
 * Add connector files to the same queue. An address is the identity: picking a file twice
 * keeps the row — and the name already typed into it — instead of resetting it.
 */
export function addSources(
  current: readonly UploadDraft[],
  rows: readonly { uri: string; label: string }[],
): UploadDraft[] {
  const known = new Set(sourceDrafts(current).map((draft) => draft.uri))
  const drafts: SourceDraft[] = []
  for (const { uri, label } of rows) {
    if (known.has(uri)) continue
    known.add(uri)
    drafts.push({ kind: 'source', id: `source:${uri}`, uri, label, title: '', error: null })
  }
  return [...current, ...drafts]
}

/**
 * The names typed for connector files, as the API takes them: by address, and only the
 * ones that were typed. A blank field is not a name, so it is not sent.
 */
export function sourceTitles(drafts: readonly SourceDraft[]): Record<string, string> {
  const titles: Record<string, string> = {}
  for (const { uri, title } of drafts) {
    const typed = title.trim()
    if (typed) titles[uri] = typed
  }
  return titles
}
