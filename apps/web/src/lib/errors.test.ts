import { describe, expect, it } from 'vitest'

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
