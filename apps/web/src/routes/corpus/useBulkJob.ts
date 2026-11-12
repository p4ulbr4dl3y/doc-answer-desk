import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'

import { useBatchDocuments } from '@/api/queries'
import type { BatchRequest } from '@/api/batch'
import { BOUNDS } from '@/lib/wire'

/**
 * One bulk act is one durable job over the selection.
 *
 * The queue shows what happened to each document, so the list only has to hand the work
 * over, go there, and say when it could not. Tagging, deleting and naming by heading differ
 * in the body they send and in nothing else, which is why the three share this.
 */
export function useBulkJob({ onQueued }: { onQueued: () => void }) {
  const batch = useBatchDocuments()
  const navigate = useNavigate()
  const [error, setError] = useState<string | null>(null)
  const busy = batch.isPending

  async function enqueue(body: BatchRequest, failure: string): Promise<boolean> {
    if (body.document_ids.length === 0 || busy) return false
    setError(null)
    if (body.document_ids.length > BOUNDS.maxFilterDocuments) {
      setError(`За один раз можно обработать не более ${BOUNDS.maxFilterDocuments} документов.`)
      return false
    }
    try {
      const job = await batch.mutateAsync(body)
      onQueued()
      void navigate({ to: '/queue', search: { job: job.job_id } })
      return true
    } catch {
      setError(failure)
      return false
    }
  }

  return { enqueue, busy, error }
}
