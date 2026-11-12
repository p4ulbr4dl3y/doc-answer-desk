import { Button, CloseButton } from './ui'

/**
 * The line a picked cell speaks through.
 *
 * The mode has to say what is picked, how to move, and show the value so that the reader
 * copies the right thing - and it has to say it here rather than under the cell, because the
 * bar must stay put while the arrows walk a table taller than the screen. It lives apart
 * from the table because it is the mode's own surface: the table keeps the grid, this keeps
 * the keys (ADR-0103).
 */
export function TablePickBar({
  where,
  value,
  onCopy,
  onLeave,
}: {
  /** The cell named by its column heading, not by "ячейка 1·1". */
  where: string
  value: string
  onCopy: () => void
  onLeave: () => void
}) {
  return (
    <div
      role="group"
      aria-label="Выбор ячейки"
      className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-control border border-rule bg-sheet px-2 py-1"
    >
      <p role="status" className="min-w-0 font-mono text-caption text-ink-soft">
        {where}
        {value ? <span className="text-ink"> · {value}</span> : null}
      </p>
      <span className="font-mono text-caption text-ink-faint max-md:hidden">↑↓←→</span>
      <div className="ml-auto flex items-center gap-1">
        <Button variant="ghost" size="sm" onClick={onCopy}>
          Копировать
        </Button>
        <CloseButton label="Выйти из выбора ячейки" onClick={onLeave} />
      </div>
    </div>
  )
}
