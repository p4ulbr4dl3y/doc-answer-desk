// @vitest-environment jsdom
import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { useDocumentScope } from './useDocumentScope'

describe('useDocumentScope', () => {
  it('updates document scope in URL search without leaking an unsent draft into ?q=', () => {
    const navigate = vi.fn()
    const corpus = {
      data: {
        documents: [
          {
            document_id: 'doc-1',
            chunks: 5,
            page_from: 1,
            page_to: 3,
            source: 'upload:dogovor.pdf',
            source_name: 'dogovor.pdf',
            title: 'Договор',
            title_source: 'ocr' as const,
            heading: '',
            origin: 'upload' as const,
            media_type: 'application/pdf',
            attrs: {},
            ingested_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    } as unknown as Parameters<typeof useDocumentScope>[0]['corpus']

    const { result } = renderHook(() =>
      useDocumentScope({
        sessionId: 's-1',
        navigate: navigate as never,
        docs: undefined,
        strict: undefined,
        corpus,
      }),
    )

    result.current.narrow({ docs: ['doc-1'] })
    expect(navigate).toHaveBeenCalledTimes(1)
    const call = navigate.mock.calls[0]?.[0] as {
      search: (prev: Record<string, unknown>) => Record<string, unknown>
      replace: boolean
      resetScroll: boolean
    }
    expect(call.replace).toBe(true)
    expect(call.resetScroll).toBe(false)
    expect(call.search({})).toEqual({ docs: ['doc-1'] })
    expect(call.search({})).not.toHaveProperty('q')
  })
})
