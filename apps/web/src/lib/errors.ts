/**
 * Every failure on the wire has one shape: `{"error": {code, message, fields?}}`.
 *
 * The client turns it into one exception type, because a screen should decide what to do
 * by `code` and `status`, not by inspecting a union of transport errors.
 */
export type ApiErrorFields = Record<string, string>

/**
 * One rejected value, in the shape the service writes it: a list of `{key, message}`, not a
 * map. `routes/errors.py` builds it from Litestar's own validation errors, so the key is a
 * field path (`query`, `body.title`) and there may be more than one message for it.
 */
type EnvelopeField = { key: string; message: string }

type Envelope = {
  code: string
  message: string
  fields?: unknown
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
  if (typeof fields === 'object' && fields !== null) parsed.fields = fields
  return parsed
}

/**
 * The refusals a form can act on, flattened to one sentence per field.
 *
 * The service sends a list (`[{key, message}]`); a map is accepted too, because that is the
 * shape a hand-written refusal tends to take and reading it costs one branch. Both become
 * the same `fields`, and two complaints about one field are joined rather than overwritten.
 */
function readFields(fields: unknown): ApiErrorFields {
  const result: ApiErrorFields = {}
  const add = (name: string, message: string) => {
    const previous = result[name]
    result[name] = previous ? `${previous}; ${message}` : message
  }
  if (Array.isArray(fields)) {
    for (const field of fields as readonly Partial<EnvelopeField>[]) {
      if (typeof field?.key !== 'string') continue
      add(field.key, typeof field.message === 'string' ? field.message : '')
    }
    return result
  }
  if (typeof fields === 'object' && fields !== null) {
    for (const [name, value] of Object.entries(fields as Record<string, unknown>)) {
      add(name, Array.isArray(value) ? value.join('; ') : String(value))
    }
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

/**
 * The sentence a reader gets for a code the API puts on the wire.
 *
 * A code is the contract (`docs/API.md`), so every refusal the adapter names has a sentence
 * here — an administrator told "the action is out of date" about a duplicate key name has
 * been told nothing. What is missing falls back to the status, never to the server's text.
 */
const BY_CODE: Record<string, string> = {
  Unauthenticated: 'Нужен действующий ключ доступа.',
  Unauthorized: 'Нужен действующий ключ доступа.',
  Forbidden: 'Ваш доступ не включает это действие.',
  NotFound: 'Не найдено: возможно, это уже удалили.',
  SourceGone: 'Изображение страницы больше недоступно.',
  JobConflict: 'Действие уже неактуально — обновите страницу.',
  JobQueueFull: 'Очередь обработки заполнена. Повторите через полминуты.',
  TurnRunning: 'Диалог ещё отвечает на прошлый вопрос — дождитесь ответа.',
  Conflict: 'Действие уже неактуально — обновите страницу.',
  ValidationError: 'Проверьте введённые данные и повторите.',
  UnprocessableEntity: 'Сервер не принял эти данные. Проверьте их и повторите.',
  StreamEnded: 'Ответ не пришёл. Попробуйте ещё раз.',
  // A turn the journal closed without an answer names the code that ended it, so a
  // reloaded dialogue can say the same thing the live screen did.
  Cancelled: 'Вы остановили ответ.',
  TransientError: 'Модель или хранилище не ответили. Попробуйте ещё раз.',
  LlmFailed: 'Модель не ответила. Попробуйте ещё раз.',
  StoreUnavailable: 'Хранилище недоступно. Попробуйте ещё раз.',
  OcrTimeout: 'Разбор страниц не успел. Попробуйте ещё раз.',
  KeyConflict: 'Такое имя ключа уже занято — выберите другое.',
  KeyInvalid: 'Ключ не сохранён: проверьте имя, права и срок.',
  LayoutConflict: 'Страницу уже изменили в другом месте — откройте её заново.',
  TicketAlreadyResolved:
    'По этому обращению разъяснение уже опубликовано — оно в базе знаний и в корпусе.',
  LayoutInvalid: 'Правка не сохранена: сервер не принял разметку страницы.',
  RateLimited: 'Слишком много запросов подряд. Подождите минуту и повторите.',
  ServiceUnavailable: 'Приложение не отвечает. Попробуйте ещё раз через минуту.',
  ConfigError: 'Эта возможность не подключена в этой сборке.',
  DeadlineExceeded: 'Ответ не успел прийти. Попробуйте ещё раз.',
  PermanentError: 'Этот файл не удалось прочитать — повтор не поможет.',
  PayloadTooLarge: 'Файл слишком большой.',
  // A 413 without the application's envelope came from a proxy in front of it, whose own
  // body limit is smaller than the application's (nginx defaults to 1 MB). «Файл слишком
  // большой» about a 2 MB file the screen had just accepted read as a broken upload.
  HTTP413:
    'Сервер стенда не пропустил файл: его прокси ограничивает размер загрузки сильнее, чем приложение. Сообщите администратору стенда.',
  UnsupportedMediaType: 'Этот формат не поддерживается.',
  MethodNotAllowed: 'Это действие здесь недоступно.',
}

/**
 * The sentence for a bare error code, when the code is all a record kept.
 *
 * A journal entry for a failed turn stores `attrs.error` - the class name - and no message:
 * the message belongs to the request that is already over, and replaying it after a reload
 * would read as a fresh failure. `null` means this build has no wording for the code, and
 * the caller picks its own general sentence.
 */
export function describeCode(code: string | undefined): string | null {
  if (!code) return null
  return BY_CODE[code] ?? null
}

/**
 * The names a form calls the fields the server refused.
 *
 * A refusal arrives as a path in the wire's own spelling (`body.name`,
 * `body.page.blocks.0.text`) with a complaint beside it written for a log — pydantic's
 * "String should have at most 64 characters". The path is translated here and only the
 * names are printed: a path this build has no word for leaves the general sentence alone,
 * because a guess about somebody else's vocabulary is worse than "check the input".
 */
const FIELD_WORDS: Record<string, string> = {
  name: 'Имя',
  title: 'Название',
  scopes: 'Права',
  expires_at: 'Срок действия',
  attrs: 'Метки',
  page: 'Страница',
  blocks: 'Блоки',
  tables: 'Таблицы',
  expected_revision: 'Версия страницы',
  document_ids: 'Документы',
  paths: 'Пути',
  sources: 'Источники',
  comment: 'Комментарий',
  rating: 'Оценка',
  action: 'Действие',
}

/** The field a path points at, without the wire's prefix or an index: `blocks.0.text`. */
function fieldPath(path: string): string {
  const parts = path.split('.').filter((part) => part !== '' && !/^\d+$/.test(part))
  const head = parts[0]
  const rest = head === 'body' || head === 'query' || head === 'path' ? parts[1] : head
  return rest ?? ''
}

/**
 * The refused fields this build has a word for, in the order the server listed them.
 *
 * Duplicates collapse: two complaints about one box are one thing to check.
 */
export function fieldWords(fields: ApiErrorFields): string[] {
  const words = new Set<string>()
  for (const path of Object.keys(fields)) {
    const word = FIELD_WORDS[fieldPath(path)]
    if (word) words.add(word)
  }
  return [...words]
}

const GENERIC = 'Не удалось выполнить действие. Попробуйте ещё раз.'

/**
 * The wire message is written for a log: an exception class, an English plugin error, a
 * parser's complaint. A screen shows what the reader can do about it, chosen by `code`
 * and `status`; the original text stays in `error.message` for diagnostics.
 */
export function describeError(error: unknown): string {
  if (!(error instanceof ApiError)) return GENERIC
  // A refused form names the box it refused when the screen has a word for it: "check the
  // input" alone sends the reader hunting through a form for the one field that is wrong.
  if (error.code === 'ValidationError') {
    const named = fieldWords(error.fields)
    if (named.length > 0) return `Проверьте: ${named.map((word) => `«${word}»`).join(', ')}.`
  }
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
      return BY_CODE.Conflict ?? GENERIC
    case 410:
      return BY_CODE.SourceGone ?? GENERIC
    case 413:
      return BY_CODE.PayloadTooLarge ?? GENERIC
    case 415:
      return BY_CODE.UnsupportedMediaType ?? GENERIC
    case 429:
      return BY_CODE.RateLimited ?? GENERIC
    default:
      return GENERIC
  }
}
