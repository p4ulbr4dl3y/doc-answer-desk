/** What the uploader accepts before a byte reaches the server. */

import { BOUNDS, UPLOAD_MEDIA_TYPES } from './wire'

// Both are the server's: `MAX_UPLOAD_BYTES` and `UPLOAD_MEDIA_TYPES` from `lib-storage`,
// generated into `lib/wire.ts`. A client list that is wider than the server's offers a
// file the API refuses; narrower, and a supported format is never offered at all (ADR-0077).
export const MAX_UPLOAD_BYTES = BOUNDS.maxUploadBytes
export const UPLOAD_MIME_TYPES = UPLOAD_MEDIA_TYPES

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

export function isAllowedUpload(file: File): boolean {
  return (UPLOAD_MIME_TYPES as readonly string[]).includes(file.type)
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
): { drafts: UploadDraft[]; rejected: string[] } {
  const known = new Set(current.map((draft) => draft.id))
  const drafts: UploadDraft[] = []
  const rejected: string[] = []
  for (const file of files) {
    if (!isAllowedUpload(file) || file.size > MAX_UPLOAD_BYTES) {
      rejected.push(file.name)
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
