/** Reading again: one page in place, or the whole document as a job (ADR-0044, ADR-0094). */
import { client, send } from './client'
import type { IngestAccepted, RereadEffort, RereadPageReport } from './types'

/**
 * Read one page again with the OCR engine.
 *
 * Writes the machine's reading of that page and rebuilds the chunks: the one repair for a
 * page the engine mangled, without paying for the other 167. `thorough` asks for the
 * engine's best reading instead of its own choice, and only a pipeline whose `/v1/info`
 * says `ocr_thorough` accepts it.
 */
export function rereadPage(
  documentId: string,
  index: number,
  effort: RereadEffort = 'auto',
): Promise<RereadPageReport> {
  return send(
    client.POST('/v1/documents/{document_id}/pages/{index}/reread', {
      params: { path: { document_id: documentId, index }, query: { effort } },
    }),
  )
}

/** Queue a re-read of the whole document; human pages are left alone (ADR-0044). */
export function rereadDocument(
  documentId: string,
  effort: RereadEffort = 'auto',
): Promise<IngestAccepted> {
  return send(
    client.POST('/v1/documents/{document_id}/reread', {
      params: { path: { document_id: documentId }, query: { effort } },
    }),
  )
}
