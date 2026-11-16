import type { RefObject } from 'react'

import { useChromeInset } from '@/hooks/useChromeInset'

import {
  OUTLINE_EMPTY,
  OUTLINE_FIELD,
  OUTLINE_GAP,
  OUTLINE_ROW,
  OUTLINE_ROW_IDLE,
  OUTLINE_ROW_PANEL,
  OUTLINE_ROW_RAIL,
} from './parts'
import type { OutlineItem } from '../hooks/useOutline'

function OutlineFilter({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className="mb-2 block">
      <span className="sr-only">Найти раздел</span>
      <input
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder="Найти раздел"
        className={OUTLINE_FIELD}
      />
    </label>
  )
}

function OutlineRow({
  item,
  current,
  gap,
  panel,
  onClick,
}: {
  item: OutlineItem
  current: boolean
  gap: boolean
  panel: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={current ? 'true' : undefined}
      className={`${OUTLINE_ROW} ${panel ? OUTLINE_ROW_PANEL : OUTLINE_ROW_RAIL} ${
        panel ? '' : 'border-transparent'
      } ${
        current
          ? panel
            ? 'bg-marker-soft/60 font-medium text-ink'
            : 'border-marker font-medium text-ink'
          : panel
            ? 'text-ink-soft can-hover:bg-marker-soft/60 can-hover:text-ink'
            : OUTLINE_ROW_IDLE
      } ${gap ? OUTLINE_GAP : ''}`}
    >
      <span className="line-clamp-2 min-w-0 flex-1" title={item.text}>
        {item.text}
      </span>
      <span className="numeric shrink-0 font-mono text-micro text-ink-faint">{item.page + 1}</span>
    </button>
  )
}

/** The contents panel of a narrow screen: the same entries as the rail, in a popover. */
export function OutlinePanel({
  items,
  current,
  breakSize,
  filter,
  onFilter,
  showFilter,
  onJump,
}: {
  items: OutlineItem[]
  current: string | null
  breakSize: number
  filter: string
  onFilter: (value: string) => void
  showFilter: boolean
  onJump: (id: string) => void
}) {
  return (
    <>
      {showFilter ? (
        <label className="mb-1 block px-1">
          <span className="sr-only">Найти раздел</span>
          <input
            type="search"
            value={filter}
            onChange={(event) => onFilter(event.target.value)}
            placeholder="Найти раздел"
            className={OUTLINE_FIELD}
          />
        </label>
      ) : null}
      {items.length === 0 ? (
        <p className={OUTLINE_EMPTY}>Ничего не нашлось.</p>
      ) : (
        <ul className="space-y-0.5">
          {items.map((item) => (
            <li key={item.id}>
              <OutlineRow
                item={item}
                current={item.id === current}
                gap={item.level === 1 || (breakSize > 0 && item.size >= breakSize)}
                panel
                onClick={() => onJump(item.id)}
              />
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

/**
 * The rail keeps the reader's heading in view, and moves nothing else.
 *
 * `scrollIntoView` would do this in one line and would also drag the window: an outline that
 * scrolls the page it describes is a map that turns the map. The rail therefore scrolls
 * itself, by the difference between the row and its own box (see `useOutlineReadingLine`).
 * It is also one control, not three hundred tab stops: the list takes a single stop and the
 * arrows move inside it, like every other list widget.
 */
export function OutlineRail({
  items,
  current,
  breakSize,
  filter,
  onFilter,
  showFilter,
  onJump,
  active,
  setActive,
  boxRef,
  rowRef,
  itemRefs,
  more,
}: {
  items: OutlineItem[]
  current: string | null
  breakSize: number
  filter: string
  onFilter: (value: string) => void
  showFilter: boolean
  onJump: (id: string) => void
  active: number
  setActive: (index: number) => void
  boxRef: RefObject<HTMLUListElement | null>
  rowRef: RefObject<HTMLButtonElement | null>
  itemRefs: RefObject<(HTMLButtonElement | null)[]>
  more: boolean
}) {
  const inset = useChromeInset()
  const railTop = inset > 0 ? inset + 12 : undefined

  return (
    <nav
      aria-label="Содержание"
      /* The rail stands under the tools' strip, not under the masthead: a column whose
         first line is half-hidden behind a sticky band is a column with no heading. */
      style={railTop ? { top: `${railTop}px` } : undefined}
      className="sticky top-[6.75rem] hidden w-56 shrink-0 self-start xl:block"
    >
      <p className="rule-label mb-2">Содержание</p>
      {showFilter ? <OutlineFilter value={filter} onChange={onFilter} /> : null}
      {/* The rail scrolls on its own. A sticky column taller than the window cannot be read
          past its own height, and a 366-entry outline is 19 000px. */}
      <ul
        ref={boxRef}
        style={railTop ? { maxHeight: `calc(100dvh - ${railTop + 88}px)` } : undefined}
        className={`max-h-[calc(100dvh-13rem)] space-y-0.5 overflow-y-auto border-l border-rule ${
          more ? 'scroll-shade' : ''
        }`}
        onKeyDown={(event) => {
          const last = items.length - 1
          if (last < 0) return
          const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0
          if (step === 0 && event.key !== 'Home' && event.key !== 'End') return
          event.preventDefault()
          const next =
            event.key === 'Home'
              ? 0
              : event.key === 'End'
                ? last
                : Math.min(last, Math.max(0, active + step))
          setActive(next)
          const node = itemRefs.current[next]
          node?.focus()
          node?.scrollIntoView({ block: 'nearest' })
        }}
      >
        {items.map((item, index) => (
          <li key={item.id}>
            <button
              type="button"
              ref={(node) => {
                itemRefs.current[index] = node
                if (node && item.id === current) rowRef.current = node
              }}
              tabIndex={index === Math.min(active, items.length - 1) ? 0 : -1}
              onClick={() => onJump(item.id)}
              aria-current={item.id === current ? 'true' : undefined}
              className={`${OUTLINE_ROW} ${OUTLINE_ROW_RAIL} border-transparent ${
                item.id === current ? 'border-marker font-medium text-ink' : OUTLINE_ROW_IDLE
              } ${item.level === 1 || (breakSize > 0 && item.size >= breakSize) ? OUTLINE_GAP : ''}`}
            >
              <span className="line-clamp-2 min-w-0 flex-1" title={item.text}>
                {item.text}
              </span>
              <span className="numeric shrink-0 font-mono text-micro text-ink-faint">
                {item.page + 1}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {items.length === 0 ? <p className={OUTLINE_EMPTY}>Ничего не нашлось.</p> : null}
    </nav>
  )
}
