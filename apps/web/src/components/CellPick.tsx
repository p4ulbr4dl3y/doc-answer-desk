import { Button, CloseButton } from './ui'

/**
 * The bar that speaks while a cell is picked.
 *
 * The mode used to name the cell and offer one act, "Копировать", and the whole table was
 * still the only way to take more than a cell: the reader who wanted the line their question
 * was about, or the column they were comparing down, had to take all of it and cut it up in
 * another program (ADR-0105). The three acts stand together because they are one decision -
 * how much of the table is leaving - and the text stays here, in the bar, rather than under
 * the cell: the arrows walk a table taller than the screen, and the bar has to stay put
 * while they do.
 */
export function CellPick({
  where,
  text,
  onCopy,
  onCopyRow,
  onCopyColumn,
  onClose,
}: {
  /** The cell's address in words: `"Сумма", строка 3`. */
  where: string
  /** The value of the picked cell, so the reader copies the right one. */
  text: string
  onCopy: () => void
  onCopyRow: () => void
  onCopyColumn: () => void
  onClose: () => void
}) {
  return (
    <div
      role="group"
      aria-label="Выбор ячейки"
      className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-control border border-rule bg-sheet px-2 py-1"
    >
      <p role="status" className="min-w-0 font-mono text-caption text-ink-soft">
        {where}
        {text ? <span className="text-ink"> · {text}</span> : null}
      </p>
      <span className="font-mono text-caption text-ink-faint max-md:hidden">↑↓←→</span>
      <div className="ml-auto flex flex-wrap items-center gap-1">
        <Button variant="ghost" size="sm" onClick={onCopy}>
          Копировать
        </Button>
        <Button variant="ghost" size="sm" aria-label="Копировать строку" onClick={onCopyRow}>
          Строку
        </Button>
        <Button variant="ghost" size="sm" aria-label="Копировать столбец" onClick={onCopyColumn}>
          Столбец
        </Button>
        <CloseButton label="Выйти из выбора ячейки" onClick={onClose} />
      </div>
    </div>
  )
}
