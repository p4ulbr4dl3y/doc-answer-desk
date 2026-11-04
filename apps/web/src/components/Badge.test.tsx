// @vitest-environment jsdom
import { readFileSync } from 'node:fs'

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { Badge } from '@/components/ui'

describe('the badge', () => {
  it('has no amber tone: the marker is never a status', () => {
    // The removed tone is a source-level fact, not only a class on one render: no caller
    // should be able to ask the badge for a marker-coloured label again.
    // Vitest runs from `apps/web`, and jsdom's `import.meta.url` is not a file URL.
    const source = readFileSync('src/components/ui.tsx', 'utf8')
    expect(source).not.toMatch(/\bamber\b/)
  })

  it('keeps the marker out of every status colour', () => {
    for (const tone of ['neutral', 'green', 'red', 'blue'] as const) {
      const { unmount } = render(<Badge tone={tone}>статус</Badge>)
      const badge = screen.getByText('статус')
      expect(badge.className).not.toContain('border-marker')
      expect(badge.className).not.toContain('bg-marker-soft')
      unmount()
    }
  })

  it('paints attention as information or error', () => {
    const { rerender } = render(<Badge tone="blue">часть данных</Badge>)
    expect(screen.getByText('часть данных').className).toContain('bg-azure-soft')

    rerender(<Badge tone="red">проверить</Badge>)
    expect(screen.getByText('проверить').className).toContain('bg-rust-soft')
  })
})
