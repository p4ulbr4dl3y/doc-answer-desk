/**
 * Copy without assuming a secure context. `navigator.clipboard` only exists on HTTPS and
 * on localhost, so a phone opening the dev server by its LAN address has none of it and
 * the modern call throws a `TypeError`. The old selection trick still works there, and it
 * needs a real click, which is exactly the situation a copy button is in.
 */
export async function copyText(text: string): Promise<boolean> {
  if (typeof window !== 'undefined' && window.isSecureContext && navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // A denied permission is not the end: the fallback asks the document instead.
    }
  }
  return copyFromSelection(text)
}

/**
 * Selects the text in an off-screen field and lets the browser copy it. iOS refuses to
 * copy from a field it considers hidden, so the field stays in the layout at 1×1 rather
 * than `display: none`, and it is focused without scrolling the page under the reader.
 */
function copyFromSelection(text: string): boolean {
  if (typeof document === 'undefined') return false
  const field = document.createElement('textarea')
  field.value = text
  field.setAttribute('readonly', '')
  field.setAttribute('aria-hidden', 'true')
  field.style.position = 'fixed'
  field.style.top = '0'
  field.style.left = '0'
  field.style.width = '1px'
  field.style.height = '1px'
  field.style.padding = '0'
  field.style.border = '0'
  field.style.opacity = '0'
  field.style.fontSize = '16px'

  const selection = document.getSelection()
  const previous = selection && selection.rangeCount > 0 ? selection.getRangeAt(0) : null

  document.body.append(field)
  field.focus({ preventScroll: true })
  field.select()
  field.setSelectionRange(0, text.length)

  let copied: boolean
  try {
    copied = document.execCommand('copy')
  } catch {
    copied = false
  }

  field.remove()
  // The reader's own selection is theirs; copying a paragraph must not eat it.
  if (previous && selection) {
    selection.removeAllRanges()
    selection.addRange(previous)
  }
  return copied
}
