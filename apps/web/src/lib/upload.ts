/** What the uploader accepts before a byte reaches the server. */

export const MAX_UPLOAD_BYTES = 64 * 1024 * 1024
export const UPLOAD_MIME_TYPES = ['application/pdf', 'image/png', 'image/jpeg'] as const

export type UploadDraft = {
  id: string
  file: File
  title: string
  error: string | null
}

export function isAllowedUpload(file: File): boolean {
  return (UPLOAD_MIME_TYPES as readonly string[]).includes(file.type)
}

export function uploadDraft(file: File): UploadDraft {
  return {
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
