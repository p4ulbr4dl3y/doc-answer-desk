import { useQuery } from '@tanstack/react-query'

import { feedbackAvailability } from '@/api/feedback'

/** Only show a submission where its durable backend and session identity are available. */
export function useFeedbackAvailability(sessionId: string, enabled: boolean, startedAt?: string) {
  const result = useQuery({
    queryKey: ['feedback', 'availability'],
    queryFn: feedbackAvailability,
    enabled,
    staleTime: 60_000,
  })
  return result.data?.available && startedAt ? { sessionId, startedAt } : undefined
}
