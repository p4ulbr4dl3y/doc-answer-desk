import { useQuery } from '@tanstack/react-query'

import * as api from '@/api/client'
import { pipelineKeys } from '@/api/keys'

/**
 * What the built pipeline can do, as `/info` publishes it.
 *
 * The deeper search is a property of the deployment, not of the request: `escalation=auto`
 * is accepted by every build and does nothing on a pipeline that holds one answerer. A
 * screen that offered the button on the strength of the request shape alone would promise a
 * second pass, charge the reader a minute, and return the same refusal.
 *
 * Identity does not change while the tab is open, so it is fetched once and kept.
 */
export function usePipeline() {
  return useQuery({
    queryKey: pipelineKeys.all,
    queryFn: api.info,
    staleTime: 5 * 60_000,
  })
}
