import type { Route } from '@playwright/test'

/**
 * How the service refuses: the one envelope every failure wears.
 *
 * `apps/api/src/ocrrag_api/routes/errors.py` builds `{"error": {code, message, fields?}}`
 * for every refusal it knows about, and `lib/errors.ts` reads exactly that shape. A fixture
 * that answered a Litestar-shaped `{status_code, detail, extra}` instead was answering a
 * service this build does not have: every imagined refusal fell through `toApiError` into
 * `HTTP<status>`, so no e2e ever exercised the branch a screen keeps for a real `code`.
 *
 * The code is a name the service puts on the wire (`routes/errors.py:50` and the handlers
 * below it), never a status: `LayoutConflict`, `JobConflict`, `JobQueueFull`, `Forbidden`,
 * `NotFound`, `SourceGone`, `ConfigError`, `KeyConflict`, `LayoutInvalid`, `PaymentRequired`.
 */
export type ErrorCode =
  | 'ConfigError'
  | 'Forbidden'
  | 'LayoutConflict'
  | 'JobConflict'
  | 'JobQueueFull'
  | 'KeyConflict'
  | 'LayoutInvalid'
  | 'MethodNotAllowed'
  | 'NotFound'
  | 'PayloadTooLarge'
  | 'SourceGone'
  | 'Unauthenticated'
  | 'ValidationError'

/** A field list as the service sends it: one entry per rejected value. */
export type ErrorField = { key: string; message: string }

export type ErrorEnvelope = {
  error: { code: ErrorCode; message: string; fields?: ErrorField[] }
}

/**
 * The body of a refusal, as the service writes it.
 *
 * Exported on its own so the client's own tests can read it: the fixture and
 * `lib/errors.ts` then agree on one shape, and a change on either side is a red test rather
 * than a silent fallback in every imagined failure.
 */
export function envelope(
  code: ErrorCode,
  message: string,
  fields: readonly ErrorField[] = [],
): ErrorEnvelope {
  return { error: fields.length > 0 ? { code, message, fields: [...fields] } : { code, message } }
}

/**
 * A route handler that refuses with `code`.
 *
 * The status is the transport's half of the answer and the code is the service's: a 409 is
 * `LayoutConflict` on a page and `JobConflict` on a job, so a fixture that named only the
 * status could not tell the two screens apart.
 */
export function refuse(status: number, code: ErrorCode, message: string) {
  return (route: Route): Promise<void> =>
    route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(envelope(code, message)),
    })
}
