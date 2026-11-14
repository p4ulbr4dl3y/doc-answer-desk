import { Link } from '@tanstack/react-router'
import { useState } from 'react'

import type { DocumentInfo } from '@/api/types'
import { Button, Checkbox } from '@/components/ui'
import { hasSelection } from '@/lib/selection'
import { addedLabel, hasTag, headingOffer, readerTags, tagLabel } from '@/lib/corpus'
import type { Tag } from '@/lib/corpus'
import { documentName, fileLabel, fileName, pagesLabel } from '@/lib/format'
import { BOUNDS } from '@/lib/wire'

import { HOVER_STEP } from './button'
import { Icon } from './icons'
import { NameEditActions } from './NameEditActions'

type Props = {
  document: DocumentInfo
  selected: boolean
  onSelect: (documentId: string, selected: boolean) => void
  onRename: (documentId: string, title: string) => Promise<void>
  onFilterTag: (tag: Tag) => void
  activeTags: readonly Tag[]
  canRename: boolean
  /** Set when another row in this list carries the same name, so the file is the difference. */
  showSource?: boolean
  /**
   * The file as it should read here: on a list of twins, only the part that differs. The list
   * decides, because it is the only place that can see what the other rows already print.
   */
  sourceLabel?: string
  /**
   * Set when the list is ordered by arrival: a row then prints the key it was sorted by.
   * Under any other order the date decides nothing, so it is not ink (ADR-0095).
   */
  showAdded?: boolean
}

/**
 * One document in the corpus table: pick it, read its name, narrow by its tag.
 *
 * A rename happens in place, not in a dialog: the name is one line, and a modal for one
 * line hides the row it belongs to. `Esc` cancels, and a failed save restores the old name
 * instead of leaving a name on screen that the server never accepted.
 */
export function DocumentRow({
  document,
  selected,
  onSelect,
  onRename,
  onFilterTag,
  activeTags,
  canRename,
  showSource = false,
  sourceLabel,
  showAdded = false,
}: Props) {
  const name = documentName(document)
  // The document's own words, or ours: `documentName` prints the server's `display_name`,
  // and the row sets it in mono exactly when that name is the stored file.
  const fromFile = name === fileLabel(document.source_name || document.source)
  // What the OCR read as the document's heading, while nobody has named the document. It
  // is the page's words, not ours and not a name: printed under the name so a row called
  // `scan_0041.pdf` can be recognised, and one press away from becoming the name.
  const offer = headingOffer(document)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(name)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  const tags = readerTags(document.attrs)
  const file = fileName(document.source_name || document.source)
  const count = document.page_to - document.page_from + 1
  const pages = count > 1 ? pagesLabel(document.page_from, document.page_to) : '1 страница'
  // The name is the identity and the file is the provenance: both at once under a row that
  // is already labelled is one line of a key the reader did not ask for. The file appears
  // only where it does work - when the name cannot tell two rows apart.
  const source = sourceLabel ?? fileLabel(document.source_name || document.source)
  const facts = [showSource && file && file !== name ? source : '', pages]
    .filter(Boolean)
    .join(' · ')
  // The day closes the line the way it closes a sentence: «12 страниц · 3 ноября».
  const added = showAdded ? addedLabel(document.added_at) : ''
  const meta = added ? `${facts} · ${added}` : facts

  function startEditing() {
    setDraft(name)
    setFailed(false)
    setEditing(true)
  }

  function cancelEditing() {
    setDraft(name)
    setEditing(false)
    setFailed(false)
  }

  async function save() {
    const title = draft.trim()
    if (!title || busy) return
    if (title === name) {
      setEditing(false)
      return
    }
    setBusy(true)
    setFailed(false)
    try {
      await onRename(document.document_id, title)
      setEditing(false)
    } catch {
      // The server kept the old name; show that instead of a name nobody stored.
      setDraft(name)
      setEditing(false)
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  return (
    <li
      // The overlay link below covers the whole row, so the row is the target, not the
      // twelve characters of its name. Selected rows take one tone step off the sheet
      // instead of a second colour: the checkbox is 16px on a row of 700. The step goes
      // towards the ink, never towards the page: the page ground is darker than the card
      // in the dark theme, so `bg-paper` painted a hole where a choice was made.
      data-picked={selected}
      className="row-lift group relative flex items-start gap-3 px-4 py-3.5"
    >
      {/* A 16px box is the glyph, not the target: the label around it is 44x44. */}
      <label className="relative z-10 flex size-11 shrink-0 items-start justify-center pt-1">
        <Checkbox checked={selected} onChange={(next) => onSelect(document.document_id, next)} />
        <span className="sr-only">Выбрать «{name}»</span>
      </label>

      <div className="min-w-0 flex-1">
        {editing ? (
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void save()
            }}
          >
            <label className="min-w-0 flex-1 basis-48">
              <span className="sr-only">Новое название</span>
              <input
                autoFocus
                value={draft}
                maxLength={BOUNDS.maxDocumentTitleChars}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Escape') cancelEditing()
                }}
                className="field min-h-11 bg-sheet px-2 md:min-h-9"
              />
            </label>
            <NameEditActions onCancel={cancelEditing} busy={busy} canSave={Boolean(draft.trim())} />
            {/* The offer is made where the name is being decided, and only fills the field:
                a heading with a misread letter is corrected before it is saved, not after. */}
            {offer && draft.trim() !== offer ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setDraft(offer)}
                disabled={busy}
                title={offer}
              >
                Взять заголовок
              </Button>
            ) : null}
          </form>
        ) : (
          <Link
            to="/corpus/$documentId"
            params={{ documentId: document.document_id }}
            // Stretched: the `::after` is the rest of the row, and it is positioned
            // against the row, not the link — so the link itself stays unpositioned. It
            // sits under the checkbox, the tag chips and the rename button, which lift
            // themselves to `z-10`, so every control keeps its own click.
            // A row whose name is the stored file has no title of its own: its name is a
            // key, so it is set as one - mono, a step smaller - instead of dressing a
            // machine string up as the document's own words.
            // A click that ends a selection belongs to the selection: the reader has just
            // dragged across a name or a heading to copy it, and opening the document would
            // throw the selection away. A click with nothing selected is still the row's own
            // action (the same rule the search row follows, ADR-0118).
            onClick={(event) => {
              if (hasSelection(window.getSelection())) event.preventDefault()
            }}
            className={`min-w-0 line-clamp-2 underline-offset-4 text-ink after:absolute after:inset-0 after:content-[''] can-hover:underline can-hover:decoration-marker can-hover:decoration-2 text-body font-medium ${
              fromFile ? 'font-mono' : 'tracking-[-0.005em]' // design-allow: R3 ADR-0038
            }`}
            title={name}
          >
            {name}
          </Link>
        )}

        {offer && !editing ? (
          // `relative z-[1]`: the link's `::after` covers the whole row and takes the pointer
          // before the text under it does. Lifting the text is what lets a drag select the
          // heading instead of starting the document.
          <p title={offer} className="relative z-[1] mt-0.5 truncate text-small text-ink-soft">
            <span className="sr-only">Заголовок в документе: </span>
            {offer}
          </p>
        ) : null}

        {meta ? (
          // One line: a file name is an identifier, and a mono one wraps inside the word —
          // three lines of it made the rows 99, 99 and 115px tall on a phone.
          <p
            title={meta}
            className="numeric relative z-[1] mt-0.5 truncate font-mono text-caption text-ink-faint"
          >
            {facts}
            {/* A bare day is clear under «Сначала новые» to the eye; a screen reader meets
                the row without the control above it, so it is told what the day is. */}
            {added ? (
              <>
                {' · '}
                <span className="sr-only">добавлен </span>
                {added}
              </>
            ) : null}
          </p>
        ) : null}

        {/* A tag in a row is a fact about this document first and a filter second, so it is
            set as a fact: mono, one line, no box. Eleven bordered chips per screen were a
            second table drawn over the list, and on a phone they made one row five lines
            tall - the dotted underline is the whole affordance, and it costs no height. */}
        {tags.length > 0 ? (
          <ul className="mt-1 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
            {tags.map((tag) => {
              const active = hasTag(activeTags, tag)
              return (
                <li key={`${tag.key}=${tag.value}`} className="relative z-10 min-w-0">
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onFilterTag(tag)}
                    className={`relative max-w-full truncate font-mono text-caption underline decoration-dotted underline-offset-2 transition-colors duration-150 ease-out-quick before:absolute before:-inset-y-3 before:inset-x-0 before:content-[''] can-hover:decoration-marker can-hover:decoration-2 ${
                      active
                        ? 'text-ink decoration-marker'
                        : 'text-ink-faint decoration-rule-strong'
                    }`}
                    // The word is 16px tall and a thumb is not: the hit area is grown by a
                    // pseudo-element, so the tag stays a line of text and still takes a tap.
                    title={tagLabel(tag)}
                  >
                    {tagLabel(tag)}
                  </button>
                </li>
              )
            })}
          </ul>
        ) : null}

        {failed ? (
          <p role="alert" className="mt-1 text-caption text-rust">
            Название не сохранилось. Попробуйте ещё раз.
          </p>
        ) : null}
      </div>

      {canRename && !editing ? (
        <button
          type="button"
          onClick={startEditing}
          aria-label={`Переименовать «${name}»`}
          title="Переименовать"
          className={`relative z-10 hidden shrink-0 items-center justify-center rounded-control text-ink-faint transition-colors duration-150 ease-out-quick can-hover:${HOVER_STEP} can-hover:text-ink md:flex md:size-8`}
        >
          <Icon name="pencil" />
        </button>
      ) : null}
    </li>
  )
}
