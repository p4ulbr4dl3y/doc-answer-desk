import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'

import type { PageBlock } from '@/api/types'
import type { FractionRect } from '@/lib/bbox'
import { BLOCK_TYPE_WORD, BLOCK_TYPES } from '@/lib/corrections'
import { blockHead, blockReads } from '@/lib/document'
import type { TableRow } from '@/lib/page-table'
import { clampInFigure, figurePopoverAnchor } from '@/lib/popover'
import { editRows } from '@/lib/table-edit'
import { tableMarkup, withTable } from '@/lib/table-markup'

import { BlockReading } from './BlockReading'
import { ConfirmInline } from './ConfirmInline'
import { TableEditor } from './TableEditor'
import { Select } from './select'
import { Button, CloseButton } from './ui'

/**
 * The block a reader pinned on the scan, with what can be done to it.
 *
 * Reading and correcting are two different jobs, and they need two different texts. Reading
 * gets the block's plain twin (`blockReads`): a person who hovers a table wants its rows, not
 * its markup (ADR-0098). Correcting gets the block's own text - the one the server stores -
 * because a form whose field holds the reader's version of the text saves the reader's
 * version: a table block arrived in this field as `| № · Продукт · ...`, and one «Сохранить»
 * turned the document's table into a paragraph with pipes in it.
 *
 * A table with parsed rows is therefore not offered as text at all: it is corrected as a grid
 * (ADR-0106), and the markup is written back by `withTable`. Markup reaches a reader only for
 * a block called a table whose rows never parsed - the one case where there is no grid to draw.
 *
 * The popover takes the keyboard when it opens and gives it back on Escape; it is closed by
 * the page around it, which owns the pin itself.
 */
export function PinnedBlock({
  block,
  rect,
  onSave,
  onDelete,
  onClose,
}: {
  block: PageBlock
  /** Where the block stands on the scan, in page fractions: the popover opens beside it. */
  rect: FractionRect
  /** Absent where a page cannot be corrected: the popover is then only a reading. */
  onSave?: ((blockId: string, text: string, type: string) => Promise<boolean>) | undefined
  onDelete?: ((blockId: string) => Promise<boolean>) | undefined
  onClose: () => void
}) {
  const [text, setText] = useState(block.text)
  const [type, setType] = useState(block.type)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const root = useRef<HTMLDivElement | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  // A type the server never named is still the block's type: dropping it from the list would
  // silently change the block the moment the reader saves something else.
  const typeOptions = useMemo(() => {
    const word = (value: string) => BLOCK_TYPE_WORD[value] ?? value
    const known = BLOCK_TYPES.map((value) => ({ value, label: word(value) }))
    return (BLOCK_TYPES as readonly string[]).includes(block.type)
      ? known
      : [...known, { value: block.type, label: word(block.type) }]
  }, [block.type])

  // Where the keyboard was when the popover opened: the block on the scan. Closing the
  // popover gives it back, so a reader who pinned a block with Enter does not have to walk
  // the page from its first control to reach the next one.
  const opener = useRef<Element | null>(null)
  useEffect(() => {
    opener.current = document.activeElement
    return () => {
      const back = opener.current
      if (back && document.contains(back) && 'focus' in back) (back as HTMLElement).focus()
    }
  }, [])

  // A popover that opens off-screen, or that leaves the keyboard where it was, looks like a
  // click that did nothing.
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      root.current?.scrollIntoView({ block: 'nearest' })
      textareaRef.current?.focus()
      textareaRef.current?.select()
    })
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [onClose])

  /** The rows of the block's first table, when there is a table to correct as a grid. */
  const [rows, setRows] = useState<TableRow[] | null>(() =>
    block.type === 'table' && block.tables.length > 0 ? editRows(block.tables[0]!) : null,
  )

  useLayoutEffect(() => {
    clampInFigure(root.current)
  }, [block.block_id, rect.x, rect.y, rect.height, rows, confirmDelete])

  return (
    <div
      ref={root}
      data-pinned-block-popover="true"
      onClick={(event) => event.stopPropagation()}
      onPointerDown={(event) => event.stopPropagation()}
      style={{
        // A grid of five columns in a card 320px wide breaks every word in it: a table is
        // corrected in the width a table is read at, and the panel gives it that width.
        ...figurePopoverAnchor(rect, Boolean(rows)),
        maxHeight: 'calc(100% - 1rem)',
      }}
      className={`absolute z-30 max-w-[calc(100%-1rem)] overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-3 text-ink shadow-pop transition-all animate-fade-in ${
        rows ? 'w-[min(100%-1rem,44rem)]' : 'w-80'
      }`}
    >
      <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-2">
        {onSave ? (
          <Select
            value={type}
            options={typeOptions}
            onChange={setType}
            label="Тип блока"
            className="w-36 shrink-0"
          />
        ) : (
          <span className="rule-label">{BLOCK_TYPE_WORD[block.type] ?? block.type}</span>
        )}
        <CloseButton label="Закрыть" onClick={onClose} />
      </div>

      {onSave ? (
        <form
          onSubmit={async (event) => {
            event.preventDefault()
            if (saving || deleting) return
            setSaving(true)
            try {
              const ok = await onSave(block.block_id, text, type)
              if (ok) onClose()
            } finally {
              setSaving(false)
            }
          }}
          className="space-y-2"
        >
          {rows ? (
            // A table is corrected as a grid wherever it is corrected (ADR-0106): the field
            // holds the block's markup here, and markup written by hand is what turned tables
            // into text. `withTable` rewrites the table this grid stands for and nothing else.
            <TableEditor
              rows={rows}
              label="Таблица блока"
              onChange={(next) => {
                setRows(next)
                setText(withTable(block.text, tableMarkup(next)))
              }}
            />
          ) : (
            <textarea
              ref={textareaRef}
              value={text}
              onChange={(event) => setText(event.target.value)}
              rows={3}
              aria-label="Текст блока"
              className="field field-sizing-content max-h-48 min-h-14 resize-y font-serif text-read py-1.5 md:text-small"
              placeholder="Текст блока…"
            />
          )}
          {confirmDelete ? (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-rule pt-2">
              <span className="text-caption text-rust">Удалить блок?</span>
              <ConfirmInline
                actionLabel="Удалить"
                busyLabel="Удаление…"
                busy={deleting}
                onCancel={() => setConfirmDelete(false)}
                onConfirm={async () => {
                  if (!onDelete || deleting) return
                  setDeleting(true)
                  try {
                    const ok = await onDelete(block.block_id)
                    if (ok) onClose()
                  } finally {
                    setDeleting(false)
                  }
                }}
              />
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2 pt-1">
              {onDelete ? (
                <Button
                  type="button"
                  variant="quietDanger"
                  size="sm"
                  disabled={saving}
                  onClick={() => setConfirmDelete(true)}
                >
                  Удалить
                </Button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-2">
                <Button type="button" variant="secondary" size="sm" onClick={onClose}>
                  Отмена
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  disabled={saving || deleting || (text === block.text && type === block.type)}
                >
                  {saving ? 'Сохранение…' : 'Сохранить'}
                </Button>
              </div>
            </div>
          )}
        </form>
      ) : (
        <div className="space-y-2">
          <BlockReading
            text={blockReads(block)}
            head={blockHead(block)}
            className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words font-serif text-small leading-5 text-ink select-text"
          />
          <div className="flex justify-end pt-1">
            <Button type="button" variant="secondary" size="sm" onClick={onClose}>
              Закрыть
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
