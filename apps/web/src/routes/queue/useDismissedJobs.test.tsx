// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { DISMISSED_JOBS_KEY, useDismissedJobs } from './useDismissedJobs'

const jobs = (...ids: string[]) => ids.map((job_id) => ({ job_id }))

beforeEach(() => {
  window.localStorage.clear()
})

describe('useDismissedJobs', () => {
  it('keeps the cleared entries hidden after a reload', () => {
    const list = jobs('a', 'b', 'c')
    const first = renderHook(() => useDismissedJobs(list))
    act(() => first.result.current.hide(['a', 'b']))
    first.unmount()

    // A new mount is what a refresh is: the memory has to come from the browser.
    const second = renderHook(() => useDismissedJobs(list))
    expect(second.result.current.ids).toEqual(['a', 'b'])
  })

  it('brings everything back on request and leaves nothing behind', () => {
    const list = jobs('a')
    const { result } = renderHook(() => useDismissedJobs(list))
    act(() => result.current.hide(['a']))
    act(() => result.current.showAll())

    expect(result.current.ids).toEqual([])
    expect(window.localStorage.getItem(DISMISSED_JOBS_KEY)).toBeNull()
  })

  it('forgets an entry the server no longer holds, so the memory cannot grow', () => {
    window.localStorage.setItem(DISMISSED_JOBS_KEY, JSON.stringify(['gone', 'a']))
    const list = jobs('a', 'b')

    const { result } = renderHook(() => useDismissedJobs(list))
    expect(result.current.ids).toEqual(['a'])

    act(() => result.current.hide(['b']))
    expect(JSON.parse(window.localStorage.getItem(DISMISSED_JOBS_KEY) ?? '[]')).toEqual(['a', 'b'])
  })

  it('does not forget anything before the server has answered', () => {
    window.localStorage.setItem(DISMISSED_JOBS_KEY, JSON.stringify(['a']))

    const { result } = renderHook(() => useDismissedJobs(undefined))

    expect(result.current.ids).toEqual(['a'])
  })

  it('treats a damaged value as nothing hidden', () => {
    window.localStorage.setItem(DISMISSED_JOBS_KEY, '{not json')

    const { result } = renderHook(() => useDismissedJobs(jobs('a')))

    expect(result.current.ids).toEqual([])
  })
})
