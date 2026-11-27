import { client, send } from './client'
import type { FeedbackRecord, FeedbackRequest } from './types'

export function feedbackAvailability(): Promise<{ available: boolean }> {
  return send(client.GET('/v1/feedback/availability'))
}

export function submitFeedback(
  sessionId: string,
  answerSeq: number,
  body: FeedbackRequest,
): Promise<FeedbackRecord> {
  return send(
    client.PUT('/v1/feedback/{session_id}/{answer_seq}', {
      params: { path: { session_id: sessionId, answer_seq: answerSeq } },
      body,
    }),
  )
}
