/**
 * One chip, wherever a tag, an origin or a attached document is picked.
 *
 * A chip is a filter or a fact, never a small card: the same square corner, the same
 * height on a phone and under a mouse, and the same two states. Three copies of the
 * string drifted on the first border that changed.
 */
export function chipClass(active: boolean, className = ''): string {
  return `inline-flex min-h-11 items-center rounded-control border px-2.5 py-1 font-mono text-caption transition-colors duration-150 ease-out-quick md:min-h-9 ${
    active
      ? 'border-ink bg-ink text-sheet'
      : 'border-rule bg-sheet text-ink-soft can-hover:border-ink-faint can-hover:text-ink'
  } ${className}`
}
