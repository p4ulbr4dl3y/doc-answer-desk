/**
 * Choosing a cell with the keyboard.
 *
 * "Выбрать ячейку" used to put a copy button in the first cell of the body and call that a
 * mode. It was not one: nothing said the mode was on, nothing moved the selection, and the
 * cell the reader wanted could be twenty rows and four columns away. A mode needs a name, a
 * way to move, a way out and a place to say where you are.
 *
 * The movement is pure and counts cells, not grid slots: "right" is the next cell of the row,
 * which is what the reader sees. "Down" keeps the column instead, and that is where a
 * `colspan` matters - the cell under a wide header is found by the grid column it covers, not
 * by its index in the row.
 */

export type Aim = { row: number; cell: number }

export type Direction = 'up' | 'down' | 'left' | 'right'

/**
 * The direction an arrow key asks for, or `undefined` for a key that is not one.
 *
 * The four keys are the mode's own: the table answers them wherever the focus is inside it,
 * and a key the table does not own must travel - Escape is the way out, and everything else
 * belongs to the page (ADR-0101).
 */
export function arrowKey(key: string): Direction | undefined {
  const steps: Record<string, Direction | undefined> = {
    ArrowUp: 'up',
    ArrowDown: 'down',
    ArrowLeft: 'left',
    ArrowRight: 'right',
  }
  return steps[key]
}

/**
 * The real grid column a cell of a row starts in.
 *
 * An index past the end of a row - a row whose last slot is owned by a `rowspan` above it -
 * is the row's last cell, not column zero: falling back to zero would walk the reader to the
 * left edge of a table they were stepping down.
 */
function startOf(columns: readonly number[][], row: number, cell: number): number {
  const starts = columns[row]
  if (!starts || starts.length === 0) return 0
  return starts[Math.min(cell, starts.length - 1)] ?? 0
}

/**
 * The cell of `row` that covers grid column `column`, or the cell that comes nearest to it.
 *
 * A row is not a rectangle: a `rowspan` above it leaves slots it does not own, and the cell
 * under a wide header starts at a different index than the header itself.
 */
export function cellAt(columns: readonly number[][], row: number, column: number): number {
  const starts = columns[row]
  if (!starts || starts.length === 0) return 0
  let best = 0
  let bestDistance = Number.POSITIVE_INFINITY
  starts.forEach((start, index) => {
    const distance = Math.abs(start - column)
    if (distance < bestDistance) {
      best = index
      bestDistance = distance
    }
  })
  return best
}

/** One step in a direction, or the same aim when the table has nothing there. */
export function moveAim(
  rows: readonly { cells: readonly unknown[] }[],
  columns: readonly number[][],
  aim: Aim,
  direction: Direction,
): Aim {
  const row = rows[aim.row]
  if (!row) return aim

  if (direction === 'left' || direction === 'right') {
    const next = aim.cell + (direction === 'left' ? -1 : 1)
    return next >= 0 && next < row.cells.length ? { ...aim, cell: next } : aim
  }

  const target = aim.row + (direction === 'up' ? -1 : 1)
  if (target < 0 || target >= rows.length) return aim
  return { row: target, cell: cellAt(columns, target, startOf(columns, aim.row, aim.cell)) }
}

/** The aim as a person reads it: the column's own heading and the row's number. */
export function aimName(
  rows: readonly {
    header?: boolean | undefined
    cells: readonly {
      text: string
      colspan?: number | undefined
      rowspan?: number | undefined
      header?: boolean | undefined
    }[]
  }[],
  columns: readonly number[][],
  aim: Aim,
  headerRows: number,
): string {
  const row = headerRows + aim.row
  const column = startOf(columns, row, aim.cell)
  const covered = (index: number, cell: number): boolean => {
    const entry = rows[index]?.cells[cell]
    const start = columns[index]?.[cell] ?? 0
    return (
      entry !== undefined &&
      entry.header === true &&
      column >= start &&
      column <= start + (entry.colspan ?? 1) - 1
    )
  }

  // The heading that names this column: the nearest header cell whose span covers it. The
  // nearest, not the first - a two-level header has "2025" under "Выручка", and the narrow
  // title is the one the reader is looking at.
  let label = ''
  for (let index = Math.min(row, headerRows) - 1; index >= 0 && label === ''; index -= 1) {
    const cells = rows[index]?.cells ?? []
    for (let cell = cells.length - 1; cell >= 0; cell -= 1) {
      if (covered(index, cell) && (rows[index]?.cells[cell]?.text.trim() ?? '') !== '') {
        label = rows[index]?.cells[cell]?.text.trim() ?? ''
        break
      }
    }
  }
  const where = label === '' ? 'ячейка' : `«${label}»`
  // Counted as the reader counts rows on the screen: the header is a row too, and a table
  // that says "строка 2" about the third line of the screen is a table that miscounts.
  return `${where}, строка ${aim.row + headerRows + 1}`
}
