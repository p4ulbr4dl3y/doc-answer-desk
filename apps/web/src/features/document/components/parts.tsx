import type { FormEvent, ReactNode } from 'react'

import type { CorrectionPage, PageReading } from '@/api/types'

import { PageEditAction } from '@/components/PageCorrection'
import { Button } from '@/components/ui'
import { useThemeState } from '@/hooks/useTheme'
import { doubted } from '@/lib/corrections'
import { pageLabel } from '@/lib/format'
import { readingNote, readingWords } from '@/lib/reading'
import { OPTION_HOVER } from '@/lib/listbox'
import { intValue } from '@/lib/search'
import { setScanTone } from '@/lib/theme'

/**
 * The lamp, for a page read in a dark room.
 *
 * A scan is evidence, so it is never recoloured to match the interface: the strongest thing
 * on offer is a dimmer, warmer page, and only when the reader asks for it. It appears next
 * to the view switch, because that is the moment a scan is on screen, and it is one control
 * for the whole document rather than one per page.
 */
export function ScanLampToggle() {
  const { tone } = useThemeState()
  const lit = tone === 'lamp'
  return (
    <button
      type="button"
      aria-pressed={lit}
      title={lit ? 'Показать скан как отсканирован' : 'Приглушить скан для тёмной комнаты'}
      onClick={() => setScanTone(lit ? 'paper' : 'lamp')}
      className={`mb-2 inline-flex min-h-11 items-center gap-1.5 rounded-control border border-rule-strong px-2 text-caption transition-colors duration-150 ease-out-quick md:min-h-7 ${
        lit ? 'bg-ink text-sheet' : 'bg-sheet text-ink-soft can-hover:text-ink'
      }`}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        className="size-3.5"
        aria-hidden="true"
      >
        <path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9V16h7v-2.1A6 6 0 0 0 12 3Z" />
      </svg>
      Лампа
    </button>
  )
}

/** The one-field way into a page, in the manners of the settings popover. */
export function PageJumpForm({
  current,
  pageCount,
  onSubmit,
}: {
  current?: number
  pageCount: number
  onSubmit: (index: number) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const page = intValue(new FormData(event.currentTarget).get('page'), { min: 1 })
    // An empty or past-the-end box is not a place in this document: the form stays open
    // rather than sending the reader to a page that does not exist.
    if (page === undefined || page > pageCount) return
    onSubmit(page - 1)
  }

  return (
    /* One knob and one act: what it is on the left, what it is set to on the right, the act
       under both. The field was `flex-1` of the whole panel and held «1» in 150 px of box,
       with «из 36» parked far from the number it belongs to — a form that spends its width
       on the empty part of a box. */
    <form onSubmit={submit} className="space-y-2">
      <label className="flex items-center justify-between gap-3">
        <span className="text-small text-ink-soft">Страница</span>
        <span className="flex items-center gap-2">
          <input
            name="page"
            type="number"
            min={1}
            max={pageCount}
            inputMode="numeric"
            autoFocus
            defaultValue={current === undefined ? '' : current + 1}
            placeholder="1"
            className="field numeric w-16 px-2 text-center font-mono [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
          />
          <span className="numeric font-mono text-caption text-ink-faint">из {pageCount}</span>
        </span>
      </label>
      {/* Not «Перейти»: the masthead already carries a button with that word for a different
          act, and two controls on one screen must not answer to one name. */}
      <Button type="submit" variant="secondary" size="sm" className="w-full">
        Открыть
      </Button>
    </form>
  )
}

/**
 * The page's own line: its number, and whatever can be done to the page.
 *
 * The folio sits on the text's axis, not on the sheet's: a page number pinned to the paper
 * edge while the column is centred reads as a mistake, and the rule under it is the
 * column's rule, not the sheet's. An act on the page stands in this line (ADR-0051 in
 * miniature), not in a row of its own above the text: a button between the page's rule and
 * its first paragraph pushed the text down by its own height on every page that had no
 * doubt to report.
 *
 * How the page was read stands beside its number (ADR-0094), in the quietest ink there is:
 * it is a fact about the text below, not a call to act, and it is absent on a pipeline
 * that reads one way only. The sentence behind the two words is the hover.
 */
export function PageMark({
  index,
  reading,
  action,
  bleed = false,
  tight = false,
}: {
  index: number
  reading?: PageReading
  action?: ReactNode
  bleed?: boolean
  tight?: boolean
}) {
  const bleedPadding = tight
    ? 'px-5 pt-6 pb-2 md:pt-10'
    : 'px-6 pt-6 pb-2 md:px-[var(--pad-sheet)] md:pt-10'

  return (
    <div
      className={`page-mark flex w-full items-baseline justify-between gap-2 ${
        bleed
          ? `max-w-none ${bleedPadding}`
          : 'mx-auto mb-4 max-w-measure border-b border-rule pb-2'
      }`}
    >
      <p className="numeric rule-label">{pageLabel(index, index)}</p>
      {reading ? (
        <span
          className="mr-auto text-caption text-ink-faint"
          title={readingNote(reading)}
          data-page-reading={reading.route}
        >
          {readingWords(reading)}
        </span>
      ) : null}
      {action}
    </div>
  )
}

/**
 * An empty page says what it is, not what it could be: promising an image on a corpus that
 * has no rasters is the one sentence a reader would check and find false.
 */
export function EmptyPageText({ scan }: { scan: boolean }) {
  return (
    <p className="mx-auto w-full max-w-measure text-small text-ink-faint">
      {scan
        ? 'На этой странице нет распознанного текста — только изображение.'
        : 'На этой странице нет распознанного текста.'}
    </p>
  )
}

/**
 * One map, two containers.
 *
 * The outline is the same 158 entries whether it stands in a column on a wide screen or in
 * a panel on a narrow one, so the row prints the same facts in the same rhythm in both:
 * 28 px under the mouse, 44 on a touch screen, one caption, one gap between a bigger rank
 * and its children. What differs is only what belongs to the container — the column's spine
 * marks the reader's place with a dark segment, the panel's row with the marker wash — and
 * the panel needs no heading because the button that opened it is already named.
 */
export const OUTLINE_ROW =
  'flex min-h-11 w-full items-baseline gap-2 py-1 text-left text-caption leading-5 transition-colors md:min-h-7'
export const OUTLINE_ROW_IDLE = `text-ink-soft ${OPTION_HOVER}`
export const OUTLINE_ROW_RAIL = '-ml-px border-l pl-2 pr-1'
export const OUTLINE_ROW_PANEL = 'rounded-control px-2'
/* `.field` keeps 16px on a touch screen; a smaller utility here would make Safari zoom the
   page on focus. The desktop height is the field's own, so only the padding differs. */
export const OUTLINE_FIELD = 'field min-h-11 px-2 md:min-h-9'
export const OUTLINE_EMPTY = 'px-2 py-1 text-small text-ink-faint'
export const OUTLINE_GAP = 'mt-3'

/**
 * The way into the editor of one page, in the voice the page deserves.
 *
 * A page the report doubts wears the button in its row of reasons; a clean page keeps it
 * quiet, in the page's own line («СТР. 12»), where it costs no height. A page shown alone
 * keeps the loud button above its text — one page is not noise, and there is no line to
 * repeat.
 */
export function PageEdit({
  editing,
  multiPage,
  index,
  empty,
}: {
  editing: {
    allowed: boolean
    editing: number | null
    correctionsByPage: Map<number, CorrectionPage>
    onOpenEditor: (index: number) => void
  }
  multiPage: boolean
  index: number
  empty: boolean
}) {
  if (!multiPage || !editing.allowed || editing.editing === index) return null
  if (doubted(editing.correctionsByPage.get(index), empty)) return null
  return <PageEditAction index={index} onClick={() => editing.onOpenEditor(index)} quiet />
}
