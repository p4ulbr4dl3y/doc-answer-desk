import { describe, expect, it } from 'vitest'

import type { KeyView } from '@/api/types'

import {
  ALL_SCOPES,
  actorLabel,
  auditLine,
  DEFAULT_SCOPES,
  expiryFrom,
  lastUsedLabel,
  rightsLabel,
  sortKeys,
  staleLine,
  stateLabel,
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
  it('names the whole set in one word', () => {
    expect(rightsLabel([...ALL_SCOPES])).toBe('всё')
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
  it('turns a preset into a moment, and "never" into nothing', () => {
    expect(expiryFrom('never', NOW)).toBeNull()
    // 90 days of 24 hours, expressed in the instant the server compares against.
    expect(expiryFrom('90d', NOW)).toBe(new Date(NOW.getTime() + 90 * 86_400_000).toISOString())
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

describe('auditLine', () => {
  const anna = key({ id: 'a1b2c3d4e5f60708', name: 'Анна П.' })

  it('names the key that acted, not its id', () => {
    expect(
      auditLine(
        { at: '2026-11-02T09:40:00', action: 'rotate', name: 'Анна П.', actor: `key:${anna.id}` },
        [anna],
        NOW,
      ),
    ).toBe('сегодня, 09:40 · секрет сменён · «Анна П.» · Анна П.')
  })

  it('calls the deployment file what an administrator can open', () => {
    expect(
      auditLine(
        { at: '2026-11-01T09:40:00', action: 'create', name: 'Борис', actor: 'token:deadbeef' },
        [anna],
        NOW,
      ),
    ).toBe('вчера, 09:40 · создан · «Борис» · файл ключей')
  })

  it('does not invent a name for a key the list no longer has', () => {
    expect(actorLabel('key:gone', [anna])).toBe('ключ')
  })
})
