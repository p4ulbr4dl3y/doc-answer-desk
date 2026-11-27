/** The file a document was made from, handed back to the reader (ADR-0109). */
import { client, send } from './client'

/**
 * The original bytes, fetched with the token like every other protected byte (ADR-0034).
 *
 * A link cannot carry the bearer header, so the file arrives as a blob and the caller
 * hands it to the browser. The server serves a PDF or a raster and answers `415` for
 * anything else: the menu offers this only where the answer can be a file.
 */
export function documentRaw(documentId: string): Promise<Blob> {
  return send(
    client.GET('/v1/documents/{document_id}/raw', {
      params: { path: { document_id: documentId } },
      parseAs: 'blob',
    }),
  )
}
