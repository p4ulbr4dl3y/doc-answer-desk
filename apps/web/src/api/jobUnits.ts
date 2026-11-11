/** One file of a job: `/v1/jobs/{id}/units/{index}`. Every call answers with the job. */
import { client, send } from './client'
import type { JobStatus } from './types'

export type JobUnitRef = { jobId: string; index: number }

const at = ({ jobId, index }: JobUnitRef) => ({ path: { job_id: jobId, index } })

/** Take a file back: a waiting one never starts, the one being read is aborted. */
export function skipJobUnit(ref: JobUnitRef): Promise<JobStatus> {
  return send(client.DELETE('/v1/jobs/{job_id}/units/{index}', { params: at(ref) }))
}

/** Name a waiting file; an empty title means the file name after all. */
export function renameJobUnit(ref: JobUnitRef & { title: string }): Promise<JobStatus> {
  return send(
    client.PATCH('/v1/jobs/{job_id}/units/{index}', {
      params: at(ref),
      body: { title: ref.title },
    }),
  )
}

/** Read one failed or unread file of a finished job again; the answer is the new job. */
export function retryJobUnit(ref: JobUnitRef): Promise<JobStatus> {
  return send(client.POST('/v1/jobs/{job_id}/units/{index}/retry', { params: at(ref) }))
}
