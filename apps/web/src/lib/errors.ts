/**
 * Every failure on the wire has one shape: `{"error": {code, message, fields?}}`.
 *
 * The client turns it into one exception type, because a screen should decide what to do
 * by `code` and `status`, not by inspecting a union of transport errors.
 */
export type ApiErrorFields = Record<string, string>

type Envelope = {
  code: string
  message: string
  fields?: Record<string, unknown>
}

export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly fields: ApiErrorFields
  readonly requestId: string | null

  constructor(
    message: string,
    options: {
      code: string
      status: number
      fields?: ApiErrorFields
      requestId?: string | null
      cause?: unknown
    },
  ) {
    super(message, { cause: options.cause })
    this.name = 'ApiError'
    this.code = options.code
    this.status = options.status
    this.fields = options.fields ?? {}
    this.requestId = options.requestId ?? null
  }
}

function readEnvelope(body: unknown): Envelope | null {
  if (typeof body !== 'object' || body === null) return null
  const error = (body as { error?: unknown }).error
  if (typeof error !== 'object' || error === null) return null
  const { code, message, fields } = error as { code?: unknown; message?: unknown; fields?: unknown }
  if (typeof code !== 'string' || typeof message !== 'string') return null
  const parsed: Envelope = { code, message }
  if (typeof fields === 'object' && fields !== null) {
    parsed.fields = fields as Record<string, unknown>
  }
  return parsed
}

function readFields(fields: Record<string, unknown> | undefined): ApiErrorFields {
  const result: ApiErrorFields = {}
  for (const [name, value] of Object.entries(fields ?? {})) {
    result[name] = Array.isArray(value) ? value.join('; ') : String(value)
  }
  return result
}

export function toApiError(status: number, body: unknown, requestId: string | null): ApiError {
  const envelope = readEnvelope(body)
  if (envelope) {
    return new ApiError(envelope.message, {
      code: envelope.code,
      status,
      fields: readFields(envelope.fields),
      requestId,
    })
  }
  const message = typeof body === 'string' && body.trim() ? body.trim() : `HTTP ${status}`
  return new ApiError(message, { code: `HTTP${status}`, status, requestId })
}

/** A transport failure has no status: the server never answered. */
export function toNetworkError(cause: unknown): ApiError {
  const message = cause instanceof Error ? cause.message : String(cause)
  return new ApiError(`Не удалось связаться с API: ${message}`, {
    code: 'NetworkError',
    status: 0,
    cause,
  })
}

/** The reader stopped waiting on purpose; this is not a failure to report. */
export class Cancelled extends Error {
  constructor() {
    super('Запрос отменён')
    this.name = 'Cancelled'
  }
}

export function isCancelled(error: unknown): boolean {
  return error instanceof Cancelled
}

export function isAbort(cause: unknown): boolean {
  return (
    (cause instanceof DOMException && cause.name === 'AbortError') ||
    (cause instanceof Error && cause.name === 'AbortError')
  )
}

export function isUnauthorized(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return String(error)
}
