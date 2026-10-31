import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import * as api from './client'
import type { MeResponse } from './types'

export const queryKeys = {
  me: ['me'] as const,
  info: ['info'] as const,
  sources: ['sources'] as const,
  jobs: ['jobs'] as const,
  job: (jobId: string) => ['jobs', jobId] as const,
  documents: (after?: string, limit?: number) =>
    ['documents', after ?? null, limit ?? null] as const,
  chunks: (documentId: string, from?: number, to?: number) =>
    ['documents', documentId, 'chunks', from ?? null, to ?? null] as const,
  sessions: ['sessions'] as const,
  session: (sessionId: string) => ['sessions', sessionId] as const,
}

/** `*` is the local principal; a token deployment names each scope explicitly. */
export function can(me: MeResponse | undefined, scope: string): boolean {
  return Boolean(me?.scopes.some((value) => value === '*' || value === scope))
}

export function useMe() {
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: api.me,
    staleTime: 60_000,
  })
}

export function useInfo() {
  return useQuery({
    queryKey: queryKeys.info,
    queryFn: api.info,
    staleTime: 60_000,
  })
}

export function useSources(enabled = true) {
  return useQuery({
    queryKey: queryKeys.sources,
    queryFn: api.sources,
    enabled,
  })
}

export function useDocuments(after?: string, limit?: number) {
  return useQuery({
    queryKey: queryKeys.documents(after, limit),
    queryFn: () => api.listDocuments({ after, limit }),
  })
}

export function useChunks(documentId: string, from?: number, to?: number) {
  return useQuery({
    queryKey: queryKeys.chunks(documentId, from, to),
    queryFn: () => api.documentChunks(documentId, { from, to }),
    enabled: documentId.length > 0,
  })
}

export function useSessions(limit = 20) {
  return useQuery({
    queryKey: [...queryKeys.sessions, 'list', limit],
    queryFn: () => api.listSessions({ limit }),
  })
}

/**
 * Older messages are fetched backwards from the newest page (`before` is a `seq`).
 * Pages are therefore newest-first; the screen flattens them in reverse to render a
 * dialogue in reading order.
 */
export function useSession(sessionId: string, limit = 30) {
  return useInfiniteQuery({
    queryKey: queryKeys.session(sessionId),
    queryFn: ({ pageParam }) => api.sessionDetail(sessionId, { before: pageParam, limit }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => last.next_before ?? undefined,
    enabled: sessionId.length > 0,
  })
}

export function useJobs(enabled = true) {
  return useQuery({
    queryKey: queryKeys.jobs,
    queryFn: api.jobs,
    enabled,
    refetchInterval: (query) => {
      const running = query.state.data?.jobs.some(
        (job) => job.state === 'queued' || job.state === 'running',
      )
      return running ? 2_000 : false
    },
  })
}

export function useJob(jobId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.job(jobId ?? ''),
    queryFn: () => api.job(jobId ?? ''),
    enabled: enabled && Boolean(jobId),
    refetchInterval: (query) => {
      const state = query.state.data?.state
      return state === 'queued' || state === 'running' ? 1_500 : false
    },
  })
}

export function useAsk() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.ask,
    onSuccess: (_answer, variables) => {
      // The prefix covers both the session list and the dialogue itself.
      void client.invalidateQueries({ queryKey: queryKeys.sessions })
      if (variables.session) {
        void client.invalidateQueries({ queryKey: queryKeys.session(variables.session) })
      }
    },
  })
}

export function useIngest() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: api.ingest,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.jobs })
    },
  })
}
