// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CreatedKey, KeysResponse, KeyView, MeResponse } from '@/api/types'
import { ApiError } from '@/lib/errors'
import { AccessScreen } from '@/routes/AccessScreen'

const hooks = vi.hoisted(() => ({
  useMe: vi.fn(),
  useKeys: vi.fn(),
  useCreateKey: vi.fn(),
  useUpdateKey: vi.fn(),
  useRotateKey: vi.fn(),
  useRevokeKey: vi.fn(),
  usePipeline: vi.fn(),
}))

vi.mock('@/api/queries', () => ({
  can: (me: MeResponse | undefined, scope: string) =>
    Boolean(me?.scopes.some((value) => value === '*' || value === scope)),
  useMe: hooks.useMe,
  useKeys: hooks.useKeys,
  useCreateKey: hooks.useCreateKey,
  useUpdateKey: hooks.useUpdateKey,
  useRotateKey: hooks.useRotateKey,
  useRevokeKey: hooks.useRevokeKey,
  usePipeline: hooks.usePipeline,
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

function mutation(overrides: Record<string, unknown> = {}) {
  return { mutate: vi.fn(), reset: vi.fn(), isPending: false, error: null, ...overrides }
}

function given(options: {
  me?: MeResponse
  keys?: KeysResponse
  create?: Record<string, unknown>
  update?: Record<string, unknown>
  rotate?: Record<string, unknown>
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
  hooks.useCreateKey.mockReturnValue(mutation(options.create))
  hooks.useUpdateKey.mockReturnValue(mutation(options.update))
  hooks.useRotateKey.mockReturnValue(mutation(options.rotate))
  hooks.useRevokeKey.mockReturnValue(mutation(options.revoke))
  // The lifetime presets come from `/v1/info`; a test that does not name a ceiling gets the
  // documented one, which is what the screen shows before the answer arrives.
  hooks.usePipeline.mockReturnValue({ data: undefined, isError: false })
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('who may open the screen', () => {
  it('turns a key without the admin scope away, in one sentence', () => {
    given({ me: READER })
    render(<AccessScreen />)
    // The verdict is the screen, so it is the page's only h1 rather than a note under one.
    expect(screen.getByRole('heading', { level: 1, name: 'Раздел недоступен' })).toBeDefined()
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

  it('opens with the count the server confirmed, and the one thing to do about it', () => {
    given({ keys: { keys: [keyView()], stale: 2 } })
    render(<AccessScreen />)
    // One sentence, and the ageing clause keeps its own words: the threshold is the fact.
    expect(
      screen.getByText('1 ключ · 2 ключа не использовались больше 30 дней — такие можно отозвать'),
    ).toBeDefined()
  })

  it('says nothing about ageing when the server counted none', () => {
    given({ keys: { keys: [keyView()], stale: 0 } })
    render(<AccessScreen />)
    expect(screen.getByText('1 ключ')).toBeDefined()
    expect(screen.queryByText(/не использовал/)).toBeNull()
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

describe('where the acts stand', () => {
  it('keeps the trigger in the head, and takes it away while the form is open', async () => {
    const user = userEvent.setup()
    given({})
    render(<AccessScreen />)

    // Nothing to read yet, so the only act on the screen is the filled one.
    const trigger = screen.getByRole('button', { name: 'Новый ключ' })
    expect(trigger.className).toContain('bg-ink')
    await user.click(trigger)

    // One act, one control: the head does not keep offering what is already on screen.
    expect(screen.queryByRole('button', { name: 'Новый ключ' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Создать ключ' })).toBeDefined()
  })

  it('leaves the trigger quiet once there is a list to read', () => {
    given({ keys: { keys: [keyView()], stale: 0 } })
    render(<AccessScreen />)
    const trigger = screen.getByRole('button', { name: 'Новый ключ' })
    expect(trigger.className).not.toContain('bg-ink')
    expect(trigger.className).toContain('bg-sheet')
  })

  it('asks the second question in the row it is about', async () => {
    const user = userEvent.setup()
    given({ keys: { keys: [keyView(), keyView({ id: 'b2', name: 'Борис' })], stale: 0 } })
    render(<AccessScreen />)

    await user.click(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' }))
    await user.click(screen.getByRole('menuitem', { name: 'Отозвать' }))

    // A band under a long table answers a click made somewhere above the fold, and reads
    // as nothing having happened; the question stands in the row that raised it.
    const question = screen.getByText(/перестанет работать сразу/)
    expect(question.closest('li')?.textContent).toContain('Анна П.')
    expect(question.closest('li')?.textContent).not.toContain('Борис')
  })
})

describe('what a phone reads', () => {
  it('prints the same four facts under the name, issue date included', () => {
    given({ keys: { keys: [keyView()], stale: 0 } })
    render(<AccessScreen />)
    const caption = screen.getByText(/ни разу · бессрочно/)
    // The four facts the row calls its own are issued, last worked, still works - and the
    // phone has no columns, so all of them stand in this caption.
    expect(caption.className).toContain('md:hidden')
    expect(caption.textContent).toContain('1 сентября')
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
    await user.click(screen.getByRole('button', { name: 'Новый ключ' }))
    await user.type(screen.getByLabelText('Имя'), 'Борис')
    await user.click(screen.getByRole('button', { name: 'Создать ключ' }))

    // What was sent is the name typed, the four reader scopes and no expiry.
    expect(create.mutate).toHaveBeenCalledWith(
      {
        name: 'Борис',
        scopes: ['ask', 'search', 'sessions:read', 'sessions:write'],
        expires_at: expect.any(String),
      },
      expect.anything(),
    )
    const sent = vi.mocked(create.mutate).mock.calls[0]?.[0] as { expires_at: string }
    expect(new Date(sent.expires_at).getTime()).toBeGreaterThan(Date.now())

    expect(screen.getByText('Секрет ключа «Борис»')).toBeDefined()
    expect(screen.getByText('ocr_secret_once')).toBeDefined()
    expect(
      screen.getByText('Показывается один раз. Передайте тому, кому выдан ключ.'),
    ).toBeDefined()
    // The form is gone while the secret is on screen: one thing to read at a time.
    expect(screen.queryByRole('button', { name: 'Создать ключ' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Готово' }))
    expect(screen.queryByText('ocr_secret_once')).toBeNull()
    // Back to the list, with the form closed: the reader came for the list, not the form.
    expect(screen.getByRole('button', { name: 'Новый ключ' })).toBeDefined()
    expect(screen.queryByRole('button', { name: 'Создать ключ' })).toBeNull()
  })

  it('does not offer to create a key with no rights', async () => {
    const user = userEvent.setup()
    given({})
    render(<AccessScreen />)

    await user.click(screen.getByRole('button', { name: 'Новый ключ' }))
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
      screen.getByText(
        '«Анна П.» перестанет работать сразу, без возврата. Диалоги и журнал останутся.',
      ),
    ).toBeDefined()

    await user.click(screen.getByRole('button', { name: 'Отмена' }))
    expect(revoke.mutate).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' }))
    await user.click(screen.getByRole('menuitem', { name: 'Отозвать' }))
    await user.click(screen.getByRole('button', { name: 'Отозвать' }))
    expect(revoke.mutate).toHaveBeenCalledWith('a1b2c3d4e5f60708', expect.anything())
  })
})

describe('one failure, one place', () => {
  it('clears an older failure before the next act', async () => {
    const user = userEvent.setup()
    const create = mutation()
    const update = mutation()
    const rotate = mutation()
    const revoke = mutation()
    given({ keys: { keys: [keyView()], stale: 0 }, create, update, rotate, revoke })
    render(<AccessScreen />)

    await user.click(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' }))
    await user.click(screen.getByRole('menuitem', { name: 'Переименовать' }))

    // A failure from a different act is not news about this one, so each start clears all
    // four: the screen can only show the error of the mutation that is actually open.
    for (const act of [create, update, rotate, revoke]) {
      expect(act.reset).toHaveBeenCalled()
    }
  })

  it('keeps a create failure beside the form that sent it', async () => {
    const user = userEvent.setup()
    given({
      keys: { keys: [keyView()], stale: 0 },
      create: {
        isError: true,
        error: new ApiError('ValidationError', { code: 'ValidationError', status: 422 }),
      },
    })
    render(<AccessScreen />)

    await user.click(screen.getByRole('button', { name: 'Новый ключ' }))

    const sentence = screen.getByText('Проверьте введённые данные и повторите.')
    expect(sentence.closest('section')?.textContent).toContain('Создать ключ')
    expect(sentence.closest('section')?.textContent).not.toContain('Анна П.')
  })

  it('keeps a failed revoke in the row it is about', async () => {
    const user = userEvent.setup()
    given({
      keys: { keys: [keyView(), keyView({ id: 'b2', name: 'Борис' })], stale: 0 },
      revoke: {
        isError: true,
        error: new ApiError('NotFound', { code: 'NotFound', status: 404 }),
      },
    })
    render(<AccessScreen />)

    await user.click(screen.getByRole('button', { name: 'Действия с ключом «Анна П.»' }))
    await user.click(screen.getByRole('menuitem', { name: 'Отозвать' }))

    const sentence = screen.getByText('Не найдено: возможно, это уже удалили.')
    const row = sentence.closest('li')
    expect(row?.textContent).toContain('Анна П.')
    expect(row?.textContent).not.toContain('Борис')
  })
})

describe('what the screen does not show', () => {
  it('has no journal: the audit trail is the API file, not a tail on this page', () => {
    given({ keys: { keys: [keyView()], stale: 0 } })
    render(<AccessScreen />)
    expect(screen.queryByRole('heading', { name: 'Журнал' })).toBeNull()
    // The facts the row carries are the ones an administrator needs about a key.
    expect(screen.getByText('ни разу')).toBeDefined()
    expect(screen.getByText('1 сентября')).toBeDefined()
  })
})
