/**
 * Changing what the screen shows, not where the reader is.
 *
 * The router resets the window to the top after every navigation it commits, which is right
 * for a new screen and wrong for a new reading state on the same one: opening a source, turning
 * a page or adding a document to a question all threw the reader back to the top of the answer
 * they were reading. A screen that navigates to itself asks for these options instead.
 */
export const KEEP_PLACE = { resetScroll: false, replace: true } as const
