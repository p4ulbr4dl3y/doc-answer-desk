import { describe, expect, it } from 'vitest'

import { hasSelection } from './selection'

/** A stand-in `Selection`: the rule reads two fields, and both are here. */
function selection(text: string, collapsed = false): Selection {
  return { isCollapsed: collapsed, toString: () => text } as Selection
}

describe('hasSelection', () => {
  it('sees selected text', () => {
    expect(hasSelection(selection('96 400'))).toBe(true)
  })

  it('does not count blank space between words as a selection', () => {
    // A double click on a space leaves a selection made of spaces: following it into the
    // document is not what anyone meant, and it is not a selection either.
    expect(hasSelection(selection('   '))).toBe(false)
  })

  it('does not count a collapsed caret as a selection', () => {
    expect(hasSelection(selection('', true))).toBe(false)
  })

  it('does not fall over without a DOM', () => {
    expect(hasSelection(null)).toBe(false)
    expect(hasSelection(undefined)).toBe(false)
  })
})
