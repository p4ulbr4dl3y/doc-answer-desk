import { describe, expect, it } from 'vitest'

import { ApiError, describeError, isUnauthorized, toApiError, toNetworkError } from './errors'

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

describe('describeError', () => {
  it('returns the message of any error', () => {
    expect(describeError(toApiError(400, ENVELOPE, null))).toBe('query is invalid')
    expect(describeError('plain')).toBe('plain')
  })
})
