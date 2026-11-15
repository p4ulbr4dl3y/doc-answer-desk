import type { RefObject } from 'react'

import { chipClass } from '@/lib/chip'
import type { Panel } from '@/lib/popover'

import { PANEL_PLACE } from './panelPlace'

import { DocumentPicker } from './DocumentPicker'
import type { DocumentOption } from './DocumentPicker'

/**
 * The documents the question is narrowed to, each one removable.
 *
 * A chip is one long document title wide unless it is allowed to shrink: a flex item's
 * automatic minimum is its content, so `truncate` inside never had a width to truncate to
 * and the chip hung past the composer's edge.
 */
export function AttachedDocuments({
  selected,
  onRemove,
}: {
  selected: readonly DocumentOption[]
  onRemove: ((id: string) => void) | undefined
}) {
  if (selected.length === 0) return null
  return (
    <ul aria-label="Вопрос по документам" className="flex flex-wrap gap-1 px-2 pt-2">
      {selected.map((doc) => (
        <li key={doc.id} className="min-w-0">
          <span className={chipClass(false, 'max-w-full min-w-0 gap-1')}>
            {/* The full title stays reachable where the chip cuts it, and the remove
                button already names it for a screen reader. */}
            <span className="truncate" title={doc.name}>
              {doc.name}
            </span>
            <button
              type="button"
              onClick={() => onRemove?.(doc.id)}
              aria-label={`Убрать ${doc.name}`}
              // A 32px glyph, a 44px target on touch.
              className="relative flex size-8 shrink-0 items-center justify-center rounded-control text-read leading-none text-ink-faint transition-colors after:absolute after:-inset-1.5 after:content-[''] can-hover:bg-rule can-hover:text-ink md:after:hidden"
            >
              ×
            </button>
          </span>
        </li>
      ))}
    </ul>
  )
}

/**
 * The document chooser, drawn inside the composer on a narrow screen and above it on a wide one.
 *
 * The picker floats only where the composer has a column of its own: from `lg` the dialogue
 * and the rail of recent dialogues stand side by side, and the panel opens over the empty
 * paper under the composer. Below `lg` the layout is one column, so a floating panel fell on
 * the section under the composer — on «Недавние диалоги» — and cut its words in half. There
 * the picker opens inside the composer card and pushes the page down instead of covering it.
 */
export function AttachPanel({
  open,
  panelRef,
  options,
  attached,
  onPick,
  onClose,
  anchor,
  room,
}: {
  open: boolean
  panelRef: RefObject<HTMLDivElement | null>
  options: readonly DocumentOption[]
  attached: readonly DocumentOption[]
  onPick: (id: string) => void
  onClose: () => void
  /** The trigger's distance from the card's left edge, measured when it opens. */
  anchor: number
  room: Panel
}) {
  if (!open) return null
  return (
    <div
      ref={panelRef}
      style={{
        left: room.side === 'over' ? undefined : anchor,
        maxHeight: room.size || undefined,
      }}
      className={`flex min-h-0 flex-col border-b border-rule p-2 lg:absolute lg:border-0 lg:p-0 ${
        room.side === 'over' ? 'lg:inset-x-0 lg:w-auto' : 'lg:w-80'
      } ${PANEL_PLACE[room.side]}`}
    >
      <div className="flex min-h-0 flex-col lg:rounded-panel lg:border lg:border-rule-strong lg:bg-sheet lg:p-3 lg:shadow-pop">
        <DocumentPicker
          options={options}
          attached={attached}
          // The composer sits on a corpus it only partly holds: the index is asked once the
          // loaded rows stop answering.
          searchable
          onPick={onPick}
          onClose={onClose}
          className="flex min-h-0 flex-col"
        />
      </div>
    </div>
  )
}
