/**
 * Bytes handed to the browser as a file.
 *
 * A download is three steps that look like one: a URL for the blob, an anchor that carries
 * the name, and a revoke so the bytes are not pinned for the rest of the session. It was
 * written twice inline first - CSV in the table, the same four lines for every other file -
 * and the inline version revoked the URL on the next line after `click()`, which is a race
 * a small CSV wins and a worksheet loses.
 */

/** The object URL, the anchor, the click, and a revoke late enough to survive the click. */
export function saveAs(blob: Blob, name: string, target: Document = document): void {
  const url = URL.createObjectURL(blob)
  const link = target.createElement('a')
  link.href = url
  link.download = name
  link.rel = 'noopener'
  // A detached anchor is ignored by Firefox: the file downloads nowhere and says nothing.
  target.body.append(link)
  link.click()
  link.remove()
  // The browser reads the blob when the navigation starts, which is after this turn.
  setTimeout(() => URL.revokeObjectURL(url), 0)
}
