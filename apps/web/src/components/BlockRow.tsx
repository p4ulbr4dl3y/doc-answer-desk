import type { Dispatch, SetStateAction } from 'react'

import { plural } from '@/lib/format'
import type { DraftBlock, PageDraft } from '@/lib/corrections'
import { editRows } from '@/lib/table-edit'
import { moveBlock, removeBlock, setTable, setText, setType } from '@/lib/corrections'

import { TableEditor } from './TableEditor'
import { Select } from './select'
import { Button } from './ui'

/**
 * One block of the page, as the editor lets a person change it: its type, its place, and its
 * body.
 *
 * The body is where a table and a paragraph part ways. A paragraph is edited as text, and a
 * table block opens its table as a grid - the rows and cells the reader saw (ADR-0106). The
 * row takes the draft it edits rather than five callbacks: every operation it performs is a
 * pure function of the draft in `corrections.ts`, and a handler per operation would describe
 * the same arrangement twice.
 */
export function BlockRow({
  block,
  position,
  draft,
  setDraft,
  typeOptions,
}: {
  block: DraftBlock
  /** The block's place on the page, counted from one, as the reader sees it. */
  position: number
  draft: PageDraft
  setDraft: Dispatch<SetStateAction<PageDraft>>
  typeOptions: readonly { value: string; label: string }[]
}) {
  const last = draft.blocks.length - 1
  const rows = block.type === 'table' && block.tables.length > 0 ? editRows(block.tables[0]) : null

  return (
    <li
      id={`edit-block-${block.id}`}
      data-block-id={block.id}
      className="space-y-1.5 border-l border-rule pl-3"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="numeric w-6 shrink-0 text-caption text-ink-faint">{position + 1}</span>
        <Select
          value={block.type}
          options={typeOptions}
          onChange={(type) => setDraft((current) => setType(current, block.id, type))}
          label={`Тип блока ${position + 1}`}
          // Wide enough for the longest word a type can have — «номер страницы» —
          // so a select never clips the name it was added to make readable.
          className="w-40 max-w-full"
        />
        <Button
          variant="ghost"
          size="sm"
          aria-label={`Поднять блок ${position + 1}`}
          title={position === 0 ? 'Первый блок на странице' : 'Выше'}
          disabled={position === 0}
          onClick={() => setDraft((current) => moveBlock(current, block.id, position - 1))}
        >
          ↑
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label={`Опустить блок ${position + 1}`}
          title={position === last ? 'Последний блок на странице' : 'Ниже'}
          disabled={position === last}
          onClick={() => setDraft((current) => moveBlock(current, block.id, position + 1))}
        >
          ↓
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label={`Удалить блок ${position + 1}`}
          onClick={() => setDraft((current) => removeBlock(current, block.id))}
        >
          ×
        </Button>
      </div>

      {/* A block named `table` whose markup did not parse has no cells to offer, and it used
          to open as ordinary text with no sign that a table had been lost. The grid cannot
          invent the table it never read, so the screen says what happened (ADR-0106). */}
      {block.type === 'table' && block.tables.length === 0 ? (
        <p className="max-w-measure text-caption text-rust" data-layout-table-lost>
          Этот блок назван таблицей, но таблицы в нём нет: строки не прочитались. Ниже — его
          разметка; правьте её как текст или распознайте страницу заново.
        </p>
      ) : null}

      {rows ? (
        <TableEditor
          rows={rows}
          label={`Таблица блока ${position + 1}`}
          onChange={(next) => setDraft((current) => setTable(current, block.id, next))}
        />
      ) : (
        // A block is edited as it is read: a textarea that clips the tail hides the mistake
        // the person came here to fix. `field-sizing` grows it to the text; the cap keeps a
        // long block from pushing the page down by a screen.
        <textarea
          value={block.text}
          rows={2}
          aria-label={`Текст блока ${position + 1}`}
          onChange={(event) =>
            setDraft((current) => setText(current, block.id, event.target.value))
          }
          className="field field-sizing-content max-h-[45dvh] min-h-16 resize-y font-serif" // design-allow: R7 ADR-0064
        />
      )}

      {block.type === 'table' && block.tables.length > 1 ? (
        <p className="max-w-measure text-caption text-ink-faint">
          В блоке <span className="numeric">{block.tables.length}</span>{' '}
          {plural(block.tables.length, 'таблица', 'таблицы', 'таблиц')}: правится первая.
        </p>
      ) : null}
    </li>
  )
}
