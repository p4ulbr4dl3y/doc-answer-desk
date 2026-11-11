// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { jobKeys } from '@/api/keys'

import { useJobFiles } from './useJobFiles'

const api = vi.hoisted(() => ({
  skipJobUnit: vi.fn(),
  renameJobUnit: vi.fn(),
  retryJobUnit: vi.fn(),
}))

vi.mock('@/api/jobUnits', () => api)

function setup() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  const onRetried = vi.fn()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return { client, onRetried, ...renderHook(() => useJobFiles(onRetried), { wrapper }) }
}

describe('useJobFiles', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('redraws the card from the answer of a skip', async () => {
    const answer = { job_id: 'job-1', state: 'running' }
    api.skipJobUnit.mockResolvedValue(answer)
    const { client, result } = setup()

    act(() => result.current.skip('job-1', 2))

    await waitFor(() => expect(client.getQueryData(jobKeys.one('job-1'))).toEqual(answer))
    expect(api.skipJobUnit.mock.calls[0]?.[0]).toEqual({ jobId: 'job-1', index: 2 })
    expect(result.current.busy).toBeNull()
  })

  it('opens the child a retry of one file answers with', async () => {
    api.retryJobUnit.mockResolvedValue({ job_id: 'job-child', state: 'queued' })
    const { onRetried, result } = setup()

    act(() => result.current.retry('job-1', 0))

    await waitFor(() => expect(onRetried).toHaveBeenCalledWith('job-child'))
  })

  it('says whether a name was saved and keeps the refusal for the card', async () => {
    api.renameJobUnit.mockResolvedValueOnce({ job_id: 'job-1', state: 'running' })
    const { result } = setup()

    let saved = false
    await act(async () => {
      saved = await result.current.rename('job-1', 1, 'Акт')
    })
    expect(saved).toBe(true)
    expect(api.renameJobUnit.mock.calls[0]?.[0]).toEqual({ jobId: 'job-1', index: 1, title: 'Акт' })

    const refusal = Object.assign(new Error('conflict'), { status: 409 })
    api.renameJobUnit.mockRejectedValueOnce(refusal)
    await act(async () => {
      saved = await result.current.rename('job-1', 1, 'Поздно')
    })
    expect(saved).toBe(false)
    await waitFor(() => expect(result.current.error).toBe(refusal))
  })
})
