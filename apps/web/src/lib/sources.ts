import { collidingNames, elideUnderNames, fileName } from './format'

/**
 * The address to print under a folder row, for the rows that need one.
 *
 * A row is named by its title or its file, and a name answers "which file" until two rows
 * carry the same one: `note.txt` from two mounted folders, or one title on two files. Only
 * then is the address the difference, and only then is it ink. Twins are counted over the
 * whole list — a search that leaves one of two on screen still has to say which it is —
 * while the shared part is dropped only between rows that share the screen.
 */
export function sourceAddresses(
  rows: readonly { uri: string; label: string }[],
  shown: readonly { uri: string; label: string }[] = rows,
): Map<string, string> {
  const colliding = collidingNames(rows.map((row) => row.label))
  return elideUnderNames(
    shown
      .filter((row) => colliding.has(row.label) && row.uri !== row.label)
      .map((row) => ({ id: row.uri, name: row.label, label: row.uri })),
  )
}

/**
 * How a sentence names files by address alone: the file name, and the whole address where
 * two of them share a name. The sentence that offers to delete `note.txt` must say which.
 */
export function sourceNames(uris: readonly string[]): string[] {
  const colliding = collidingNames(uris.map(fileName))
  return uris.map((uri) => {
    const name = fileName(uri)
    return name && !colliding.has(name) ? name : uri
  })
}
