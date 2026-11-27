import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import * as api from '@/api/client'
import { batchDocuments, ingest, uploadDocuments } from '@/api/batch'
import { jobKeys } from '@/api/keys'
import { applyJobFrame, subscribeJobStream } from '@/api/stream/jobs'
import type { JobsResponse } from '@/api/types'

export function useJobs(enabled = true, stream = false) {
  const client = useQueryClient()
  const [streamLive, setStreamLive] = useState(false)

  useEffect(() => {
    if (!enabled || !stream) return
    const stop = subscribeJobStream((frame) => {
      const current = client.getQueryData<JobsResponse>(jobKeys.all)
      const next = applyJobFrame(current, frame)
      if (next.list) client.setQueryData(jobKeys.all, next.list)
      if (next.job) client.setQueryData(jobKeys.one(next.job.job_id), next.job)
    }, setStreamLive)
    return () => {
      stop()
      setStreamLive(false)
    }
  }, [client, enabled, stream])

  return useQuery({
    queryKey: jobKeys.all,
    queryFn: api.jobs,
    enabled,
    refetchInterval: (query) => {
      if (enabled && stream && streamLive) return false
      const running = query.state.data?.jobs.some(
        (job) => job.state === 'queued' || job.state === 'running',
      )
      return running ? 2_000 : false
    },
  })
}

export function useJob(jobId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: jobKeys.one(jobId ?? ''),
    queryFn: () => api.job(jobId ?? ''),
    enabled: enabled && Boolean(jobId),
    refetchInterval: (query) => {
      const state = query.state.data?.state
      return state === 'queued' || state === 'running' ? 1_500 : false
    },
  })
}

export function useIngest() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ingest,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: jobKeys.all })
    },
  })
}

/** Queue OCR for one uploaded file; the job appears in the same list as a connector run. */
export function useUpload() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: uploadDocuments,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: jobKeys.all })
    },
  })
}

/** A read-only diff of connector and index; the mutation shape keeps one loading state. */
export function useScanSources() {
  return useMutation({ mutationFn: api.scanSources })
}

/**
 * Stop a job. The server answers with the job as it is now, so the detail view updates
 * immediately; polling finishes the transition when the last OCR await returns.
 */
export function useCancelJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.cancelJob,
    onSuccess: (job) => {
      client.setQueryData(jobKeys.one(job.job_id), job)
      void client.invalidateQueries({ queryKey: jobKeys.all })
    },
  })
}

/** A retry is a new job: the list grows, and the screen opens the child, not the parent. */
export function useRetryJob() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.retryJob,
    onSuccess: (job) => {
      client.setQueryData(jobKeys.one(job.job_id), job)
      void client.invalidateQueries({ queryKey: jobKeys.all })
    },
  })
}

/** Submit one durable job for a selection. */
export function useBatchDocuments() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: batchDocuments,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: jobKeys.all })
    },
  })
}
