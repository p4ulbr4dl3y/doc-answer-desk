// @vitest-environment jsdom
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { Select } from '@/components/select'
import { Button, Checkbox, IconButton, Radio } from '@/components/ui'
import { ConfirmInline } from '@/components/ConfirmInline'
import { ErrorNotice } from '@/components/ErrorNotice'
import { NameEditActions } from '@/components/NameEditActions'

describe('the drawn checkbox', () => {
  it('keeps the platform role and reports the new answer', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Checkbox checked={false} onChange={onChange} aria-label="Строгий поиск" />)

    await user.click(screen.getByRole('checkbox', { name: 'Строгий поиск' }))
    expect(onChange).toHaveBeenCalledWith(true)
  })

  it('draws the tick itself, never the platform box', () => {
    const { container } = render(<Checkbox checked onChange={vi.fn()} aria-label="Выбрано" />)
    const input = screen.getByRole('checkbox', { name: 'Выбрано' })
    // `appearance-none`: the browser's own rounded square is painted over, not borrowed.
    expect(input.className).toContain('appearance-none')
    const paths = [...container.querySelectorAll('path')].map((path) => path.getAttribute('d'))
    expect(paths).toEqual(['M2 6.2 4.7 9 10 3.4'])
  })

  it('says "partly" with a dash instead of pretending to be off', () => {
    const { container } = render(
      <Checkbox checked={false} indeterminate onChange={vi.fn()} aria-label="Часть выбрана" />,
    )
    // The input property, not a class: that is what assistive tech reads and what the
    // `peer-indeterminate` shape follows.
    expect((screen.getByRole('checkbox') as HTMLInputElement).indeterminate).toBe(true)
    const paths = [...container.querySelectorAll('path')].map((path) => path.getAttribute('d'))
    expect(paths).toContain('M2.5 6h7')
  })

  it('is silent about a disabled box and does not answer clicks', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Checkbox checked={false} disabled onChange={onChange} aria-label="Недоступно" />)

    await user.click(screen.getByRole('checkbox'))
    expect(onChange).not.toHaveBeenCalled()
  })
})

describe('the drawn radio', () => {
  it('is a radio group member, not a checkbox', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(
      <label>
        <Radio name="expiry" checked={false} onChange={onChange} />
        90 дней
      </label>,
    )

    const radio = screen.getByRole('radio', { name: '90 дней' })
    expect(radio.getAttribute('name')).toBe('expiry')
    await user.click(radio)
    expect(onChange).toHaveBeenCalledWith(true)
  })
})

describe('the drawn select', () => {
  it('draws its list outside the panel that would clip it', async () => {
    const user = userEvent.setup()
    // The request settings cap the popover's height with `overflow-y-auto`; a list drawn
    // inside that box loses its bottom rows and gains a scrollbar around itself.
    render(
      <div className="overflow-y-auto" data-testid="panel">
        <Select
          value="10"
          options={[
            { value: '5', label: '5' },
            { value: '10', label: '10' },
          ]}
          onChange={vi.fn()}
          label="Сколько фрагментов показать"
        />
      </div>,
    )

    await user.click(screen.getByRole('combobox', { name: 'Сколько фрагментов показать' }))
    const list = screen.getByRole('listbox')

    // The list scrolls itself; what must not be above it is the clamping panel.
    expect(list.closest('[data-testid="panel"]')).toBeNull()
    expect(list.parentElement).toBe(document.body)
  })

  it('closes on the click that lands outside it, list or not', async () => {
    const user = userEvent.setup()
    render(
      <Select
        value="10"
        options={[{ value: '10', label: '10' }]}
        onChange={vi.fn()}
        label="Сколько фрагментов показать"
      />,
    )

    const trigger = screen.getByRole('combobox', { name: 'Сколько фрагментов показать' })
    await user.click(trigger)
    // A click inside the portalled list belongs to the select, not to the page behind it.
    await user.click(screen.getByRole('option', { name: '10' }))
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('anchors its list to the right edge when aligned to the end', async () => {
    const user = userEvent.setup()
    const spy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      top: 40,
      bottom: 76,
      left: 600,
      right: 744,
      width: 144,
      height: 36,
      x: 600,
      y: 40,
      toJSON: () => ({}),
    })
    try {
      render(
        <Select
          value="added"
          align="end"
          options={[
            { value: 'added', label: 'Сначала новые' },
            { value: 'title', label: 'По названию' },
          ]}
          onChange={vi.fn()}
          label="Сортировка"
        />,
      )

      await user.click(screen.getByRole('combobox', { name: 'Сортировка' }))
      const list = screen.getByRole('listbox')
      expect(list.style.right).toBe(`${window.innerWidth - 744}px`)
      expect(list.style.left).toBe('')
    } finally {
      spy.mockRestore()
    }
  })
})

describe('the inline confirmation', () => {
  it('puts the safe choice first, focused, and the act last', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    const onConfirm = vi.fn()
    render(
      <ConfirmInline
        actionLabel="Удалить"
        busyLabel="Удаляю…"
        onCancel={onCancel}
        onConfirm={onConfirm}
      />,
    )

    const cancel = screen.getByRole('button', { name: 'Отмена' })
    const act = screen.getByRole('button', { name: 'Удалить' })
    expect(cancel).toHaveFocus()
    // The safe control comes before the act in the reading order, not after it.
    expect(cancel.compareDocumentPosition(act) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    await user.click(act)
    expect(onConfirm).toHaveBeenCalled()
    await user.click(cancel)
    expect(onCancel).toHaveBeenCalled()
  })

  it('says what it is doing while it runs and cannot be pressed twice', () => {
    render(
      <ConfirmInline
        actionLabel="Удалить"
        busyLabel="Удаляю…"
        busy
        onCancel={vi.fn()}
        onConfirm={vi.fn()}
      />,
    )

    expect(screen.getByRole('button', { name: 'Удаляю…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Отмена' })).toBeDisabled()
  })
})

describe('the button', () => {
  it('never lets a hover repaint a disabled control', () => {
    // A disabled button sits exactly where the pointer is: under «Спросить» of an empty
    // field. An unguarded `hover:bg` beats the `disabled:bg` beside it — `:hover` is one
    // more pseudo-class — and the label disappears into its own background.
    for (const variant of ['primary', 'secondary', 'ghost', 'quietDanger', 'danger'] as const) {
      const { unmount } = render(
        <Button variant={variant} disabled>
          Спросить
        </Button>,
      )
      const button = screen.getByRole('button', { name: 'Спросить' })
      const hover = button.className.split(' ').filter((one) => one.includes('can-hover:'))
      expect(hover.length).toBeGreaterThan(0)
      for (const one of hover) expect(one.startsWith('enabled:can-hover:')).toBe(true)
      unmount()
    }
  })
})

describe('icon actions', () => {
  it('names the action, keeps the sign decorative and does not submit by default', async () => {
    const onClick = vi.fn()
    render(<IconButton icon="pencil" label="Правка страницы 2" onClick={onClick} />)
    const button = screen.getByRole('button', { name: 'Правка страницы 2' })
    expect(button).toHaveAttribute('type', 'button')
    expect(button).toHaveAttribute('title', 'Правка страницы 2')
    expect(button).toHaveClass('w-11', 'min-h-11')
    expect(button.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    await userEvent.click(button)
    expect(onClick).toHaveBeenCalledOnce()
  })

  it('reports a pressed state and refuses a second press while busy', async () => {
    const onClick = vi.fn()
    const view = render(<IconButton icon="eye" label="Показать" pressed onClick={onClick} />)
    expect(screen.getByRole('button', { name: 'Показать' })).toHaveAttribute('aria-pressed', 'true')
    view.rerender(<IconButton icon="eye" label="Показать" busy onClick={onClick} />)
    const button = screen.getByRole('button', { name: 'Показать' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-busy', 'true')
    expect(button.querySelector('svg')).toHaveClass('motion-safe:animate-spin')
    await userEvent.click(button)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('finishes a rename through the form and keeps cancellation available', async () => {
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault())
    const onCancel = vi.fn()
    render(
      <form onSubmit={onSubmit}>
        <NameEditActions onCancel={onCancel} />
      </form>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    expect(onSubmit).toHaveBeenCalledOnce()
    await userEvent.click(screen.getByRole('button', { name: 'Отмена' }))
    expect(onCancel).toHaveBeenCalledOnce()
  })

  it('does not save an empty name or cancel a request already in flight', () => {
    const view = render(<NameEditActions onCancel={vi.fn()} canSave={false} />)
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Отмена' })).toBeEnabled()
    view.rerender(<NameEditActions onCancel={vi.fn()} busy />)
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Отмена' })).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('Сохраняю…')
  })

  it('keeps the error in words and names the operation behind the retry sign', async () => {
    const onRetry = vi.fn()
    render(<ErrorNotice error="Связь прервалась" title="Поиск не выполнился" onRetry={onRetry} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Связь прервалась')
    const retry = screen.getByRole('button', { name: 'Повторить' })
    expect(retry).toHaveAttribute('title', 'Повторить: Поиск не выполнился')
    await userEvent.click(retry)
    expect(onRetry).toHaveBeenCalledOnce()
  })
})
