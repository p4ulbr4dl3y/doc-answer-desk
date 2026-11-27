import { CopyButton } from './CopyButton'
import { Button, CloseButton } from './ui'

/**
 * The bar that speaks while a cell is picked. The cell uses the product's one copy
 * feedback; row and column keep their words because they name different amounts of data,
 * not three interchangeable copy buttons (ADR-0101, ADR-0107).
 */
export function CellPick({
  where,
  text,
  onCopyRow,
  onCopyColumn,
  onClose,
}: {
  /** The cell's address in words: `"Сумма", строка 3`. */
  where: string
  /** The value of the picked cell, so the reader copies the right one. */
  text: string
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
      <p
        role="status"
        className="min-w-0 max-w-full break-words font-mono text-caption text-ink-soft"
      >
        {where}
        {text ? <span className="text-ink"> · {text}</span> : null}
      </p>
      <span className="font-mono text-caption text-ink-faint max-md:hidden">↑↓←→</span>
      <div className="ml-auto flex flex-wrap items-center gap-1">
        {/* A new pick is a new copy: the previous cell's tick must not speak for this one. */}
        <CopyButton
          resetKey={`${where}\u0000${text}`}
          text={text}
          idle="Копировать"
          done="Ячейка скопирована"
        />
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
