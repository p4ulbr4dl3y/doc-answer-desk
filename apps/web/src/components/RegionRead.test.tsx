// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/errors'

import { RegionRead } from './RegionRead'

const BOX = { x0: 100, y0: 200, x1: 400, y1: 700 }

describe('RegionRead', () => {
  it('shows what the engine read before anyone accepts it', () => {
    render(
      <RegionRead
        box={BOX}
        busy={false}
        error={null}
        texts={['выручка 2025', 'EBITDA']}
        onInsert={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )

    expect(screen.getByText('выручка 2025')).toBeInTheDocument()
    expect(screen.getByText('EBITDA')).toBeInTheDocument()
    expect(screen.getByText('Прочитано: 2 блока')).toBeInTheDocument()
    // Page units of the drawn rectangle are not what the reader came here to learn.
    expect(screen.queryByText(/300 × 500/)).not.toBeInTheDocument()
  })

  it('hands the lines to the editor when a person accepts them', () => {
    const onInsert = vi.fn()
    render(
      <RegionRead
        box={BOX}
        busy={false}
        error={null}
        texts={['выручка 2025']}
        onInsert={onInsert}
        onDismiss={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Вставить в правку' }))

    expect(onInsert).toHaveBeenCalledOnce()
  })

  it('says a figure had no text instead of showing an empty panel', () => {
    render(
      <RegionRead
        box={BOX}
        busy={false}
        error={null}
        texts={[]}
        onInsert={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )

    expect(screen.getByText(/Движок не увидел здесь текста/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Вставить в правку' })).toBeNull()
  })

  it('translates a refused rectangle into what the person can do about it', () => {
    render(
      <RegionRead
        box={BOX}
        busy={false}
        error={new ApiError('выделите область покрупнее', { code: 'ConfigError', status: 400 })}
        texts={[]}
        onInsert={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )

    expect(screen.getByText(/слишком мелкая или целиком вне страницы/)).toBeInTheDocument()
  })

  it('distinguishes an unreadable region from a mistake in the rectangle', () => {
    render(
      <RegionRead
        box={BOX}
        busy={false}
        error={
          new ApiError('no recording for these bytes', { code: 'PermanentError', status: 422 })
        }
        texts={[]}
        onInsert={vi.fn()}
        onDismiss={vi.fn()}
      />,
    )

    expect(screen.getByText(/не смог прочитать эту область/)).toBeInTheDocument()
  })
})
