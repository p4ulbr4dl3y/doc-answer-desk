import { describe, expect, it } from 'vitest'

import type { KeyView } from '@/api/types'

import {
  ALL_SCOPES,
  DEFAULT_SCOPES,
  expiryFrom,
  expiryPresets,
  createdLabel,
  lastUsedLabel,
  rightsLabel,
  sortKeys,
  staleLine,
  stateLabel,
  summaryLine,
  usageLine,
} from './access'

function key(overrides: Partial<KeyView> = {}): KeyView {
  return {
    id: 'a1b2c3d4e5f60708',
    name: 'Анна П.',
    hint: 'ocr_abcd…wxyz',
    scopes: ['ask'],
    status: 'active',
    created_at: '2026-09-01T10:00:00Z',
    created_by: 'key:root',
    expires_at: null,
    revoked_at: null,
    last_used_at: null,
    usage: { requests: 0, questions: 0, searches: 0, uploads: 0, refusals: 0 },
    ...overrides,
  }
}

// Local midnight, because "today" is a calendar question, not an instant.
const NOW = new Date(2026, 10, 2, 12, 0, 0)

describe('rightsLabel', () => {
  it('names the whole set in one statement of breadth, not a shrug', () => {
    expect(rightsLabel([...ALL_SCOPES])).toBe('полный доступ')
    expect(rightsLabel(['ask', 'search'])).toBe('вопросы, поиск')
    expect(rightsLabel([])).toBe('ничего')
  })

  it('passes an unknown scope through instead of hiding it', () => {
    expect(rightsLabel(['ask', 'teleport'])).toBe('вопросы, teleport')
  })
})

describe('usageLine', () => {
  it('says nothing when the key never asked or searched', () => {
    expect(
      usageLine({ requests: 12, questions: 0, searches: 0, uploads: 0, refusals: 0 }),
    ).toBeNull()
    expect(usageLine(undefined)).toBeNull()
  })

  it('counts only the work a person recognises, in the right plural', () => {
    expect(usageLine({ requests: 30, questions: 21, searches: 2, uploads: 1, refusals: 0 })).toBe(
      '21 вопрос · 2 поиска · 1 загрузка',
    )
  })

  it('reports a refusal, because a key asking for what it may not do is news', () => {
    expect(usageLine({ requests: 3, questions: 0, searches: 0, uploads: 0, refusals: 2 })).toBe(
      '2 отказа',
    )
  })
})

describe('lastUsedLabel', () => {
  it('never prints a date for a key that was never used', () => {
    expect(lastUsedLabel(null, NOW)).toBe('ни разу')
    expect(lastUsedLabel('not a date', NOW)).toBe('ни разу')
  })

  it('counts days up to a week, then names the day', () => {
    expect(lastUsedLabel('2026-11-02T09:10:00', NOW)).toBe('сегодня')
    expect(lastUsedLabel('2026-11-01T23:00:00', NOW)).toBe('вчера')
    expect(lastUsedLabel('2026-10-29T10:00:00', NOW)).toBe('4 дня назад')
    expect(lastUsedLabel('2026-10-20T10:00:00', NOW)).toBe('20 октября')
    expect(lastUsedLabel('2025-12-31T10:00:00', NOW)).toBe('31 декабря 2025 г.')
  })
})

describe('stateLabel', () => {
  it('reads the end of a key in one cell', () => {
    expect(stateLabel(key(), NOW)).toBe('бессрочно')
    expect(stateLabel(key({ expires_at: '2026-12-01T00:00:00' }), NOW)).toBe('до 1 декабря')
    expect(stateLabel(key({ status: 'expired', expires_at: '2026-10-01T00:00:00' }), NOW)).toBe(
      'истёк 1 октября',
    )
    expect(stateLabel(key({ status: 'revoked' }), NOW)).toBe('отозван')
  })
})

describe('staleLine', () => {
  it('is silent when nothing is stale', () => {
    expect(staleLine(0)).toBeNull()
    expect(staleLine(-1)).toBeNull()
  })

  it('agrees with the number it prints', () => {
    expect(staleLine(1)).toBe('1 ключ не использовался больше 30 дней — такой можно отозвать')
    expect(staleLine(3)).toBe('3 ключа не использовались больше 30 дней — такие можно отозвать')
    expect(staleLine(11)).toBe('11 ключей не использовались больше 30 дней — такие можно отозвать')
  })
})

describe('expiryFrom', () => {
  const TTL = { default: 90, max: 365 }

  it('turns bounded presets into expiry instants', () => {
    expect(expiryFrom('short', TTL, NOW)).toBe(
      new Date(NOW.getTime() + 30 * 86_400_000).toISOString(),
    )
    expect(expiryFrom('default', TTL, NOW)).toBe(
      new Date(NOW.getTime() + 90 * 86_400_000).toISOString(),
    )
  })

  /**
   * The ceiling is the deployment's (`OCRAG_KEYS_MAX_TTL_DAYS`), and the server issues
   * `min(default, max)`. A form that offered the constant proposed a lifetime the server
   * refuses with `KeyInvalid` — which is exactly what a deployment configured for 30 saw.
   */
  it('never offers a lifetime the deployment would refuse', () => {
    const clipped = { default: 90, max: 30 }
    expect(expiryPresets(clipped)).toEqual([{ choice: 'default', days: 30 }])
    expect(expiryFrom('default', clipped, NOW)).toBe(
      new Date(NOW.getTime() + 30 * 86_400_000).toISOString(),
    )
  })

  it('offers both presets when the ceiling leaves room for both', () => {
    expect(expiryPresets(TTL)).toEqual([
      { choice: 'default', days: 90 },
      { choice: 'short', days: 30 },
    ])
  })
})

describe('sortKeys', () => {
  it('shows the newest key first', () => {
    const older = key({ id: 'older', created_at: '2026-01-01T00:00:00Z' })
    const newer = key({ id: 'newer', created_at: '2026-10-01T00:00:00Z' })
    expect(sortKeys([older, newer]).map((item) => item.id)).toEqual(['newer', 'older'])
  })
})

describe('defaults', () => {
  it('grants a working reader what a reader does, and no administration', () => {
    expect([...DEFAULT_SCOPES]).toEqual(['ask', 'search', 'sessions:read', 'sessions:write'])
    expect(DEFAULT_SCOPES).not.toContain('keys:admin')
  })
})

describe('createdLabel', () => {
  it('gives "ни разу" a starting point, and names the year only when it is not this one', () => {
    expect(createdLabel(key({ created_at: '2026-09-01T10:00:00' }), NOW)).toBe('1 сентября')
    expect(createdLabel(key({ created_at: '2025-09-01T10:00:00' }), NOW)).toBe('1 сентября 2025 г.')
  })
})

describe('summaryLine', () => {
  const anna = key({ id: 'a1b2c3d4e5f60708', status: 'active' })
  const boris = key({ id: 'b1b2c3d4e5f60708', status: 'revoked' })

  it('says nothing about an empty list: the empty state is the sentence', () => {
    expect(summaryLine([], 0)).toBeNull()
  })

  it('counts what is on screen, and keeps the ageing clause last', () => {
    expect(summaryLine([anna], 0)).toBe('1 ключ')
    expect(summaryLine([anna, boris], 0)).toBe('2 ключа · 1 отозван')
    expect(summaryLine([anna, boris], 1)).toBe(
      '2 ключа · 1 отозван · 1 ключ не использовался больше 30 дней — такой можно отозвать',
    )
  })
})
