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
  const message =
    typeof body === 'string' && body.trim() ? body.trim() : 'Приложение ответило ошибкой'
  return new ApiError(message, { code: `HTTP${status}`, status, requestId })
}

/** A transport failure has no status: the app never answered. */
export function toNetworkError(cause: unknown): ApiError {
  return new ApiError('Нет связи с приложением. Проверьте подключение и повторите.', {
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

/**
 * The pipeline has no stage for what was asked. A deployment may legitimately be built
 * without a connector — the folder card then has nothing to show, and it is not a failure
 * to report to a reader.
 */
export function isConfigError(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'ConfigError'
}

/** The sentence a reader gets for a code the API puts on the wire. */
const BY_CODE: Record<string, string> = {
  Unauthenticated: 'Нужен действующий ключ доступа.',
  Unauthorized: 'Нужен действующий ключ доступа.',
  Forbidden: 'Ваш доступ не включает это действие.',
  NotFound: 'Не найдено: возможно, это уже удалили.',
  SourceGone: 'Изображение страницы больше недоступно.',
  JobConflict: 'Действие уже неактуально — обновите страницу.',
  ValidationError: 'Проверьте введённые данные и повторите.',
  StreamEnded: 'Ответ не пришёл. Попробуйте ещё раз.',
}

const GENERIC = 'Не удалось выполнить действие. Попробуйте ещё раз.'

/**
 * The wire message is written for a log: an exception class, an English plugin error, a
 * parser's complaint. A screen shows what the reader can do about it, chosen by `code`
 * and `status`; the original text stays in `error.message` for diagnostics.
 */
export function describeError(error: unknown): string {
  if (!(error instanceof ApiError)) return GENERIC
  const byCode = BY_CODE[error.code]
  if (byCode) return byCode
  // A transport failure already carries a sentence written for a person.
  if (error.status === 0) return error.message
  switch (error.status) {
    case 401:
      return BY_CODE.Unauthenticated ?? GENERIC
    case 403:
      return BY_CODE.Forbidden ?? GENERIC
    case 404:
      return BY_CODE.NotFound ?? GENERIC
    case 409:
      return BY_CODE.JobConflict ?? GENERIC
    case 410:
      return BY_CODE.SourceGone ?? GENERIC
    case 413:
      return 'Файл слишком большой.'
    case 415:
      return 'Этот формат не поддерживается.'
    default:
      return GENERIC
  }
}
