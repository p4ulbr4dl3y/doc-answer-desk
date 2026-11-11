import type { Page } from '@playwright/test'

/**
 * The wire format the browser parses. A route can fulfil a stream only as one whole body,
 * so frames are concatenated; the delayed variant lives in `live-answer.spec.ts`, where a
 * patched `fetch` appends them over time.
 */
export function sse(event: string, data: unknown): string {
  return `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`
}

export type StreamedAnswer = {
  text: string
  citations?: unknown[]
  refused?: boolean | null
  truncated?: boolean
}

/** Deltas that rebuild the answer, then the whole answer, exactly as the server orders them. */
export function answerStream(
  answer: StreamedAnswer,
  { namespace = 'default', session = null as string | null, messageSeq = 0, questionSeq = 0 } = {},
): string {
  const words = answer.text.match(/\S+\s*/g) ?? []
  return [
    ...words.map((text) => sse('delta', { text })),
    sse('answer', {
      namespace,
      session,
      message_seq: messageSeq,
      question_seq: questionSeq,
      answer: { grounding: 'answerer', attrs: {}, citations: [], ...answer },
    }),
  ].join('')
}

/** Answer `/ask/stream` with a finished turn while recording the request body. */
export async function routeAnswer(
  page: Page,
  answer: StreamedAnswer,
  onRequest?: (body: Record<string, unknown>) => void,
): Promise<void> {
  await page.route('**/ask/stream', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>
    onRequest?.(body)
    await route.fulfill({
      status: 200,
      headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
      body: answerStream(answer, {
        session: typeof body.session === 'string' ? body.session : null,
      }),
    })
  })
}
