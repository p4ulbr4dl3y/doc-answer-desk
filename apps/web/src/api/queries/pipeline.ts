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

/**
 * Whether this build's OCR has a slower, better reading to give on request (ADR-0094).
 *
 * False until `/info` answers and on any pipeline that reads one way only: «прочитать
 * точно» is offered on what the engine can do, never on what the request shape allows.
 */
export function useThoroughReading(): boolean {
  return usePipeline().data?.ocr_thorough ?? false
}
