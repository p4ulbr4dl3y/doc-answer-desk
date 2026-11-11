import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'

import { renameJobUnit, retryJobUnit, skipJobUnit } from '@/api/jobUnits'
import { jobKeys } from '@/api/keys'
import type { JobStatus } from '@/api/types'
import type { JobFileActions } from '@/components/JobFiles'

/**
 * The three things a reader does to one file of a job, as one object a card can be handed.
 *
 * Every call answers with the job, so the card redraws from the response instead of waiting
 * for the next poll. A retry answers with the child, and the screen opens it.
 */
export function useJobFiles(onRetried: (jobId: string) => void): JobFileActions {
  const client = useQueryClient()
  const settle = (job: JobStatus) => {
    client.setQueryData(jobKeys.one(job.job_id), job)
    void client.invalidateQueries({ queryKey: jobKeys.all })
  }
  const skip = useMutation({ mutationFn: skipJobUnit, onSuccess: settle })
  const rename = useMutation({ mutationFn: renameJobUnit, onSuccess: settle })
  const retry = useMutation({
    mutationFn: retryJobUnit,
    onSuccess: (job) => {
      settle(job)
      onRetried(job.job_id)
    },
  })
  const { mutate: skipFile, variables: skipping, isPending: skipBusy, error: skipError } = skip
  const { mutateAsync: renameFile, isPending: renameBusy, error: renameError } = rename
  const { mutate: retryFile, variables: retrying, isPending: retryBusy, error: retryError } = retry

  return useMemo(() => {
    const busy = skipBusy ? skipping : retryBusy ? retrying : undefined
    return {
      skip: (jobId, index) => skipFile({ jobId, index }),
      retry: (jobId, index) => retryFile({ jobId, index }),
      rename: async (jobId, index, title) => {
        try {
          await renameFile({ jobId, index, title })
          return true
        } catch {
          // Printed by the card: the file may have started a moment ago.
          return false
        }
      },
      busy: busy ?? null,
      renaming: renameBusy,
      error: skipError ?? renameError ?? retryError,
    }
  }, [
    skipFile,
    retryFile,
    renameFile,
    skipBusy,
    skipping,
    retryBusy,
    retrying,
    renameBusy,
    skipError,
    renameError,
    retryError,
  ])
}
