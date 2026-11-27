/**
 * Whether anything on the page was selected when a click happened.
 *
 * A result row is one link: `::after` stretches it over the whole row so that a click on empty
 * space opens the document. That cover catches a drag as well, so the text sits above it
 * (`z-index`), and the link asks: if the reader has just selected something, the click belongs
 * to the selection, not to a navigation. Otherwise a quotation could be selected but not
 * copied — releasing the button would already be on its way to the document.
 *
 * `null` is an environment without `document.getSelection` (the server, a test without a DOM):
 * no selection, and the row behaves as it did before this change.
 */
export function hasSelection(selection: Selection | null | undefined): boolean {
  return Boolean(selection && !selection.isCollapsed && selection.toString().trim() !== '')
}
