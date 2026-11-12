/**
 * A block's text as a reader reads it, where the screen has no table to draw.
 *
 * The text is the server's plain twin (ADR-0098): a table arrives one row per line, its cells
 * divided by `·`, and the markup never reaches the reader. A table read this way is still read
 * by its columns (ADR-0104): when the block's own rows say its first row is the header, that
 * line is drawn as what it is - the names of the columns - so the labels do not look like one
 * more row of data above the five that follow them.
 *
 * The header comes as a flag, not as a guess about the text: the caller knows the table's rows
 * (`blockHead`), and a line that merely looks like a header is a line.
 */
export function BlockReading({
  text,
  head = false,
  className,
}: {
  text: string
  /** Whether the first line names the columns of the table below it. */
  head?: boolean
  /** The wrapper's own classes: the tooltip and the popover read at different sizes. */
  className?: string
}) {
  const [first, ...rest] = text.split('\n')
  const header = head && rest.length > 0 && first ? first : undefined
  return (
    <>
      {header ? (
        <p
          data-block-head="true"
          className="mb-1 border-b border-rule pb-1 font-sans font-medium text-ink"
        >
          {header}
        </p>
      ) : null}
      <p className={className}>{header ? rest.join('\n') : text}</p>
    </>
  )
}
