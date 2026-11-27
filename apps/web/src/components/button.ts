import type { ButtonHTMLAttributes, Ref } from 'react'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'quietDanger' | 'danger'
export type ButtonSize = 'sm' | 'md'

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  size?: ButtonSize
  ref?: Ref<HTMLButtonElement>
}

/**
 * The one step a surface takes when the pointer arrives: towards the ink, never towards
 * the page. `bg-paper` cuts a hole in the dark theme because the page is darker than the
 * sheet there; a rule tint moves in the same direction in both themes.
 */
export const HOVER_STEP = 'bg-rule/60'

/*
 * Every hover is guarded by `enabled:`. A disabled button is still under the pointer — it
 * is disabled precisely where the reader is looking — and an unguarded `hover:bg` outranks
 * the `disabled:bg` that sits beside it, because `:hover` is one more pseudo-class. The
 * «Спросить» of an empty field turned into a pale box with no word in it that way: the
 * hover painted `bg-ink-soft` and the disabled label kept `text-ink-soft`.
 */
export const VARIANTS: Record<ButtonVariant, string> = {
  /*
   * The disabled state still reads as the page's action: it loses contrast, not its
   * shape. A pale rectangle where a black button used to be reads as a broken screen.
   *
   * The fill is dropped, not replaced: a filled `rule` rectangle is a plane one step off
   * the desk (1.13:1 at night), so the control turned into a smudge on the paper. An outline
   * of `rule-strong` with the label in `ink-faint` keeps the button's box, its size and its
   * place, and keeps the label at 6.5:1 — quiet, not illegible.
   */
  primary:
    'bg-ink text-sheet enabled:can-hover:bg-ink-soft active:translate-y-px disabled:border disabled:border-rule-strong disabled:bg-transparent disabled:text-ink-faint disabled:active:translate-y-0',
  secondary: `border border-rule-strong bg-sheet text-ink enabled:can-hover:border-ink-faint enabled:can-hover:${HOVER_STEP} disabled:text-ink-soft disabled:border-rule-strong disabled:bg-sheet`,
  ghost: `text-ink-soft enabled:can-hover:${HOVER_STEP} enabled:can-hover:text-ink aria-expanded:bg-rule aria-expanded:text-ink disabled:text-ink-faint`,
  // A rare destructive action stays reachable without competing with reading actions.
  quietDanger: 'text-rust enabled:can-hover:bg-rust-soft disabled:text-rust/40',
  danger: 'bg-rust-fill text-on-danger enabled:can-hover:bg-rust-fill/90 disabled:bg-rust-fill/40',
}

export const SIZES: Record<ButtonSize, string> = {
  // A phone needs 44px; a mouse does not, so the desktop value stays compact.
  sm: 'min-h-11 px-3 py-1.5 text-small md:min-h-8 md:px-2.5 md:py-1',
  md: 'min-h-11 px-3.5 py-2 text-body md:min-h-9',
}

/**
 * The button's own box, for the places where the control cannot be a `<button>`: a file
 * field is activated through its `<label>`, and a second shape that looks pressable next
 * to it would only ask the reader which of the two identical things to press.
 */
export function buttonClass({
  variant = 'primary',
  size = 'md',
  className = '',
}: {
  variant?: ButtonVariant
  size?: ButtonSize
  className?: string
} = {}): string {
  return `inline-flex cursor-pointer items-center justify-center gap-2 rounded-control font-medium transition-[background-color,border-color,color,transform] duration-150 ease-out-quick focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ink disabled:cursor-not-allowed motion-safe:active:scale-[0.97] disabled:active:scale-100 ${VARIANTS[variant]} ${SIZES[size]} ${className}`
}
