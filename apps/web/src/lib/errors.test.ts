import { describe, expect, it } from 'vitest'

import { envelope, refuse } from '../../e2e/fixtures/errors'
import type { ErrorCode } from '../../e2e/fixtures/errors'
import {
  ApiError,
  describeError,
  isConfigError,
  isUnauthorized,
  toApiError,
  toNetworkError,
} from './errors'

const ENVELOPE = {
  error: {
    code: 'ValidationError',
    message: 'query is invalid',
    fields: { query: ['too long', 'empty'] },
  },
}

describe('toApiError', () => {
  it('reads the single error envelope', () => {
    const error = toApiError(400, ENVELOPE, 'req-1')
    expect(error).toBeInstanceOf(ApiError)
    expect(error.code).toBe('ValidationError')
    expect(error.message).toBe('query is invalid')
    expect(error.status).toBe(400)
    expect(error.requestId).toBe('req-1')
    expect(error.fields).toEqual({ query: 'too long; empty' })
  })

  it('keeps a string body when it is not an envelope', () => {
    const error = toApiError(502, 'upstream is down', null)
    expect(error.code).toBe('HTTP502')
    expect(error.message).toBe('upstream is down')
  })

  it('falls back to a plain sentence when the body is empty', () => {
    const error = toApiError(403, '', null)
    expect(error.message).toBe('Приложение ответило ошибкой')
    expect(error.code).toBe('HTTP403')
    expect(error.fields).toEqual({})
  })

  it('ignores a malformed envelope', () => {
    const error = toApiError(500, { error: { code: 42, message: null } }, null)
    expect(error.code).toBe('HTTP500')
  })
})

describe('toNetworkError', () => {
  it('has no status and keeps the cause off the screen', () => {
    const cause = new Error('boom')
    const error = toNetworkError(cause)
    expect(error.status).toBe(0)
    expect(error.code).toBe('NetworkError')
    expect(error.message).not.toContain('boom')
    expect(error.cause).toBe(cause)
  })
})

describe('isUnauthorized', () => {
  it('is true only for a 401 ApiError', () => {
    expect(isUnauthorized(toApiError(401, ENVELOPE, null))).toBe(true)
    expect(isUnauthorized(toApiError(403, ENVELOPE, null))).toBe(false)
    expect(isUnauthorized(new Error('nope'))).toBe(false)
  })
})

describe('isConfigError', () => {
  it('separates "this pipeline has no such stage" from a failure', () => {
    const missing = toApiError(
      400,
      { error: { code: 'ConfigError', message: "pipeline has no 'connector' stage" } },
      null,
    )
    expect(isConfigError(missing)).toBe(true)
    expect(isConfigError(toApiError(400, ENVELOPE, null))).toBe(false)
    expect(isConfigError(new Error('nope'))).toBe(false)
  })
})

describe('describeError', () => {
  it('turns a validation code into a sentence a reader can act on', () => {
    expect(describeError(toApiError(400, ENVELOPE, null))).toBe(
      'Проверьте введённые данные и повторите.',
    )
  })

  it('never shows the server text of an internal failure', () => {
    const error = toApiError(
      500,
      { error: { code: 'OcrFailed', message: 'unlimited: unparsable model output at p.2' } },
      null,
    )
    expect(describeError(error)).toBe('Не удалось выполнить действие. Попробуйте ещё раз.')
    expect(describeError(error)).not.toContain('model output')
  })

  it('keeps the human sentence of a transport failure', () => {
    expect(describeError(toNetworkError(new Error('boom')))).toContain('Нет связи')
  })

  it('maps a bare status when the body has no envelope', () => {
    expect(describeError(toApiError(404, 'no such document', null))).toBe(
      'Не найдено: возможно, это уже удалили.',
    )
    expect(describeError(toApiError(415, 'unsupported', null))).toBe(
      'Этот формат не поддерживается.',
    )
  })

  it('does not echo a non-API error', () => {
    expect(describeError(new Error('TypeError: x is undefined'))).toBe(
      'Не удалось выполнить действие. Попробуйте ещё раз.',
    )
    expect(describeError('plain')).toBe('Не удалось выполнить действие. Попробуйте ещё раз.')
  })
})

/**
 * Every refusal the adapter names is answered in the screen's own language.
 *
 * A code without a sentence falls back to the status and then to the generic line, which is
 * how a duplicate key name used to be reported as "the action is out of date" — a true
 * shape of a refusal and the wrong fact about it. The list is the adapter's published
 * vocabulary (`apps/api/src/ocrrag_api/routes/errors.py`); a code added there without a
 * word here keeps the generic sentence, and the PR that adds it belongs to this test.
 */
const REFUSALS: readonly (readonly [string, number])[] = [
  ['Unauthenticated', 401],
  ['Forbidden', 403],
  ['NotFound', 404],
  ['MethodNotAllowed', 405],
  ['PayloadTooLarge', 413],
  ['UnsupportedMediaType', 415],
  ['PermanentError', 422],
  ['Conflict', 409],
  ['JobConflict', 409],
  ['JobQueueFull', 429],
  ['KeyConflict', 409],
  ['KeyInvalid', 400],
  ['LayoutConflict', 409],
  ['LayoutInvalid', 400],
  ['RateLimited', 429],
  ['SourceGone', 410],
  ['ConfigError', 400],
  ['DeadlineExceeded', 503],
  ['ServiceUnavailable', 503],
  ['StreamEnded', 502],
  ['ValidationError', 400],
]

describe('describeError answers every published refusal in Russian', () => {
  it.each(REFUSALS)('%s has its own Russian sentence', (code, status) => {
    const error = toApiError(status, { error: { code, message: 'Key name already exists' } }, null)
    const sentence = describeError(error)
    expect(sentence).not.toBe('Не удалось выполнить действие. Попробуйте ещё раз.')
    expect(sentence).not.toMatch(/[A-Za-z]/)
  })

  it('tells a taken key name from a stale page, though both are 409', () => {
    const taken = toApiError(409, { error: { code: 'KeyConflict', message: 'duplicate' } }, null)
    const stale = toApiError(409, { error: { code: 'LayoutConflict', message: 'stale' } }, null)
    expect(describeError(taken)).not.toBe(describeError(stale))
    expect(describeError(taken)).toContain('имя ключа')
  })
})

describe('describeError names the field of a refused form', () => {
  const refused = (fields: readonly { key: string; message: string }[]) =>
    toApiError(
      400,
      { error: { code: 'ValidationError', message: 'invalid request', fields } },
      null,
    )

  it('translates the wire path and never quotes the server', () => {
    const error = refused([
      { key: 'body.name', message: 'String should have at most 64 characters' },
    ])
    expect(describeError(error)).toBe('Проверьте: «Имя».')
    expect(describeError(error)).not.toContain('characters')
  })

  it('lists several refused fields once each, in the order the server named them', () => {
    const error = refused([
      { key: 'body.name', message: 'too short' },
      { key: 'body.scopes', message: 'too short' },
      { key: 'body.name', message: 'too short' },
    ])
    expect(describeError(error)).toBe('Проверьте: «Имя», «Права».')
  })

  it('reads a nested path to the field a form knows', () => {
    const error = refused([{ key: 'body.page.blocks.0.text', message: 'blank block' }])
    expect(describeError(error)).toBe('Проверьте: «Страница».')
  })

  it('keeps the general sentence for a field this build has no word for', () => {
    const error = refused([{ key: 'body.password', message: 'wrong shape' }])
    expect(describeError(error)).toBe('Проверьте введённые данные и повторите.')
    expect(describeError(error)).not.toContain('shape')
  })
})

/**
 * The fixture and the client read one envelope.
 *
 * Every imagined refusal in the picture stand and the flows travels through
 * `e2e/fixtures/errors.ts`; the app reads it through `toApiError`. Two copies of the shape
 * would drift silently: the fixtures would keep answering a `detail`, the client would keep
 * falling back to `HTTP<status>`, and every e2e would stay green while checking a sentence
 * no real refusal ever produces.
 */
describe('the e2e fixture speaks the envelope the client parses', () => {
  const CODES: ErrorCode[] = [
    'ConfigError',
    'Forbidden',
    'JobConflict',
    'JobQueueFull',
    'LayoutConflict',
    'NotFound',
    'SourceGone',
    'Unauthenticated',
    'ValidationError',
  ]

  it.each(CODES)('keeps the code %s on the way in', (code) => {
    const error = toApiError(409, envelope(code, 'служебный текст'), null)
    expect(error.code).toBe(code)
    expect(error.message).toBe('служебный текст')
  })

  it('carries a field list without losing it', () => {
    const error = toApiError(
      400,
      envelope('ValidationError', 'invalid request', [{ key: 'query', message: 'too long' }]),
      null,
    )
    expect(error.code).toBe('ValidationError')
    expect(error.fields).toEqual({ query: 'too long' })
  })

  it('is what `refuse` puts on the wire', async () => {
    // The handler is the other half of the fixture: a body assembled here must be the body
    // the routes answer with, so the check reads the handler's own JSON.
    let body = ''
    const route = {
      fulfill: ({ body: sent }: { body?: string }) => {
        body = sent ?? ''
        return Promise.resolve()
      },
    }
    await refuse(409, 'LayoutConflict', 'revision 3 is stale')(route as never)
    const error = toApiError(409, JSON.parse(body), null)
    expect(error.code).toBe('LayoutConflict')
    expect(error.message).toBe('revision 3 is stale')
  })
})

describe('describeError tells a proxy limit from the application limit', () => {
  it('says the stand refused a file the application would take', () => {
    const app = toApiError(413, { error: { code: 'PayloadTooLarge', message: 'too big' } }, null)
    const proxy = toApiError(413, '<html><title>413 Request Entity Too Large</title></html>', null)
    expect(describeError(app)).toBe('Файл слишком большой.')
    expect(describeError(proxy)).toContain('прокси')
  })
})
