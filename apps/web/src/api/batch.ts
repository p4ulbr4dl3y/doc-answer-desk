/** Batch requests are queued once; individual results belong to the job ledger. */
import { client, send } from './client'
import type { components } from './schema'
import type { IngestAccepted } from './types'

export type BatchRequest = components['schemas']['BatchRequest']

export function batchDocuments(body: BatchRequest): Promise<IngestAccepted> {
  return send(client.POST('/v1/documents/batch', { body }))
}

export function uploadDocuments(
  items: readonly { file: File; title: string }[],
): Promise<IngestAccepted> {
  const form = new FormData()
  for (const { file } of items) form.append('files', file, file.name)
  const titles = JSON.stringify(items.map(({ title }) => title.trim()))
  form.append('titles', titles)
  return send(
    client.POST('/v1/documents/uploads', {
      body: { files: items.map(({ file }) => file.name), titles },
      bodySerializer: () => form,
    }),
  )
}
