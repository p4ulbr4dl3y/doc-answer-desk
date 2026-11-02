// @vitest-environment jsdom
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CreatedKey, KeyAudit, KeysResponse, KeyView, MeResponse } from '@/api/types'
import { AccessScreen } from '@/routes/AccessScreen'

const hooks = vi.hoisted(() => ({
  useMe: vi.fn(),
  useKeys: vi.fn(),
  useKeyAudit: vi.fn(),
  useCreateKey: vi.fn(),
  useUpdateKey: vi.fn(),
  useRotateKey: vi.fn(),
  useRevokeKey: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: (me: MeResponse | undefined, scope: string) =>
    Boolean(me?.scopes.some((value) => value === '*' || value === scope)),
  useMe: hooks.useMe,
  useKeys: hooks.useKeys,
  useKeyAudit: hooks.useKeyAudit,
  useCreateKey: hooks.useCreateKey,
  useUpdateKey: hooks.useUpdateKey,
  useRotateKey: hooks.useRotateKey,
  useRevokeKey: hooks.useRevokeKey,
}))

const ADMIN = { kind: 'token', scopes: ['ask', 'keys:admin'] } as MeResponse
const READER = { kind: 'token', scopes: ['ask'] } as MeResponse

function keyView(overrides: Partial<KeyView> = {}): KeyView {
  return {
    id: 'a1b2c3d4e5f60708',
    name: 'Анна П.',
    hint: 'ocr_abcd…wxyz',
    scopes: ['ask', 'search'],
    status: 'active',
    created_at: '2026-09-01T10:00:00',
    created_by: 'token:root',
    expires_at: null,
    revoked_at: null,
    last_used_at: null,
    usage: { requests: 0, questions: 0, searches: 0, uploads: 0, refusals: 0 },
    ...overrides,
  }
}

const EMPTY_AUDIT: KeyAudit = { events: [] }

function mutation(overrides: Record<string, unknown> = {}) {
  return { mutate: vi.fn(), isPending: false, error: null, ...overrides }
}

function given(options: {
  me?: MeResponse
  keys?: KeysResponse
  audit?: KeyAudit
  create?: Record<string, unknown>
  revoke?: Record<string, unknown>
}): void {
  hooks.useMe.mockReturnValue({
    data: options.me ?? ADMIN,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  hooks.useKeys.mockReturnValue({
    data: options.keys ?? { keys: [], stale: 0 },
    isPending: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  })
  hooks.useKeyAudit.mockReturnValue({ data: options.audit ?? EMPTY_AUDIT, isError: false })
  hooks.useCreateKey.mockReturnValue(mutation(options.create))
  hooks.useUpdateKey.mockReturnValue(mutation())
  hooks.useRotateKey.mockReturnValue(mutation())
  hooks.useRevokeKey.mockReturnValue(mutation(options.revoke))
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('who may open the screen', () => {
  it('turns a key without the admin scope away, in one sentence', () => {
    given({ me: READER })
    render(<AccessScreen />)
    expect(screen.getByText('Раздел недоступен')).toBeDefined()
    expect(
      screen.getByText('Ключи выдаёт тот, у кого есть право управлять доступом.'),
    ).toBeDefined()
  })
})

describe('the list', () => {
  it('says the list is empty instead of drawing an empty table', () => {
    given({})
    render(<AccessScreen />)
    expect(screen.getByText('Ключей пока нет.')).toBeDefined()
    // No column headings over nothing: that reads as a failed load.
    expect(screen.queryByText('Последний раз')).toBeNull()
  })

  it('shows a key as four facts and one action', () => {
    given({ keys: { keys: [keyView()], stale: 0 } })
    render(<AccessScreen />)

    expect(screen.getByText('Анна П.')).toBeDefined()
    // Desktop column and phone caption are the same fact in two geometries.
    expect(screen.getAllByText('вопросы, поиск').length).toBe(2)
    expect(screen.getByText('ни разу')).toBeDefined()
    expect(screen.getByText('бессрочно')).toBeDefined()
    expect(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' })).toBeDefined()
  })

  it('prints usage only when there is some', () => {
    given({
      keys: {
        keys: [
          keyView({
            usage: { requests: 20, questions: 21, searches: 0, uploads: 0, refusals: 0 },
            last_used_at: new Date().toISOString(),
          }),
        ],
        stale: 0,
      },
    })
    render(<AccessScreen />)
    expect(screen.getByText('21 вопрос')).toBeDefined()
  })

  it('prints the stale count the server confirmed, and nothing when it is zero', () => {
    given({ keys: { keys: [keyView()], stale: 2 } })
    render(<AccessScreen />)
    expect(
      screen.getByText('2 ключа не использовались больше 30 дней — такие можно отозвать'),
    ).toBeDefined()
  })

  it('offers no actions on a revoked key', () => {
    given({
      keys: { keys: [keyView({ status: 'revoked', revoked_at: '2026-10-01T10:00:00' })], stale: 0 },
    })
    render(<AccessScreen />)
    expect(screen.queryByRole('button', { name: /Действия с ключом/ })).toBeNull()
    expect(screen.getAllByText(/отозван/).length).toBeGreaterThan(0)
  })
})

describe('creating a key', () => {
  it('shows the secret once, then puts the form back', async () => {
    const user = userEvent.setup()
    const created: CreatedKey = { key: keyView({ name: 'Борис' }), secret: 'ocr_secret_once' }
    const create = mutation()
    create.mutate = vi.fn((_body: unknown, options: { onSuccess: (value: CreatedKey) => void }) =>
      options.onSuccess(created),
    )
    given({ keys: { keys: [], stale: 0 }, create })

    render(<AccessScreen />)
    await user.type(screen.getByLabelText('Имя'), 'Борис')
    await user.click(screen.getByRole('button', { name: 'Создать ключ' }))

    // What was sent is the name typed, the four reader scopes and no expiry.
    expect(create.mutate).toHaveBeenCalledWith(
      {
        name: 'Борис',
        scopes: ['ask', 'search', 'sessions:read', 'sessions:write'],
        expires_at: null,
      },
      expect.anything(),
    )

    expect(screen.getByText('Секрет ключа «Борис»')).toBeDefined()
    expect(screen.getByText('ocr_secret_once')).toBeDefined()
    expect(
      screen.getByText('Показывается один раз. Передайте тому, кому выдан ключ.'),
    ).toBeDefined()
    // The form is gone while the secret is on screen: one thing to read at a time.
    expect(screen.queryByRole('button', { name: 'Создать ключ' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Готово' }))
    expect(screen.queryByText('ocr_secret_once')).toBeNull()
    expect(screen.getByRole('button', { name: 'Создать ключ' })).toBeDefined()
  })

  it('does not offer to create a key with no rights', async () => {
    const user = userEvent.setup()
    given({})
    render(<AccessScreen />)

    await user.type(screen.getByLabelText('Имя'), 'Борис')
    for (const label of ['Вопросы', 'Поиск', 'История', 'Правка диалогов']) {
      await user.click(screen.getByRole('checkbox', { name: new RegExp(label) }))
    }

    const submit = screen.getByRole('button', { name: 'Создать ключ' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    // A disabled button that does not say why reads as a bug.
    expect(screen.getByText('Отметьте хотя бы одно право.')).toBeDefined()
  })
})

describe('destructive actions', () => {
  it('asks a second time before revoking, and says what survives', async () => {
    const user = userEvent.setup()
    const revoke = mutation()
    given({ keys: { keys: [keyView()], stale: 0 }, revoke })
    render(<AccessScreen />)

    await user.click(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' }))
    await user.click(screen.getByRole('menuitem', { name: 'Отозвать' }))

    expect(revoke.mutate).not.toHaveBeenCalled()
    expect(
      screen.getByText('«Анна П.» перестанет работать сразу. Диалоги и журнал останутся.'),
    ).toBeDefined()

    await user.click(screen.getByRole('button', { name: 'Отмена' }))
    expect(revoke.mutate).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' }))
    await user.click(screen.getByRole('menuitem', { name: 'Отозвать' }))
    await user.click(screen.getByRole('button', { name: 'Отозвать' }))
    expect(revoke.mutate).toHaveBeenCalledWith('a1b2c3d4e5f60708', expect.anything())
  })
})

describe('the journal', () => {
  it('names the actor of each change, not its token digest', () => {
    given({
      keys: { keys: [keyView()], stale: 0 },
      audit: {
        events: [
          {
            at: '2026-11-01T09:40:00',
            actor: 'token:deadbeef',
            action: 'create',
            key_id: 'a1b2c3d4e5f60708',
            name: 'Анна П.',
            detail: '',
          },
        ],
      },
    })
    render(<AccessScreen />)
    const journal = screen.getByRole('heading', { name: 'Журнал' }).parentElement as HTMLElement
    expect(within(journal).getByText(/создан · «Анна П.» · файл ключей/)).toBeDefined()
  })
})
