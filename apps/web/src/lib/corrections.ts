import type { BlockEdit, Page, PageBlock, PageLayoutBody } from '@/api/types'
import type { TableRow } from './page-table'
import { toTable } from './table-edit'
import { tableMarkup, withTable } from './table-markup'
import { BLOCK_TYPES as VOCABULARY_BLOCK_TYPES } from './wire'

/**
 * A page being corrected, as an editor holds it.
 *
 * The unit is the whole page, not a diff (ADR-0044): re-recognition renumbers blocks, so a
 * patch would be applied to ids that no longer exist. Everything here is a pure function on
 * a draft, which is what makes the editor testable without a browser and the save a single
 * `PUT` rather than a queue of small writes.
 *
 * `revision` travels with the draft: it is the page the editor opened, and the server
 * refuses the write if someone else has moved it since. That refusal is the feature.
 */

/**
 * Types the OCR emits and the chunker treats differently.
 *
 * The set is `BlockType` from the core, generated into `lib/wire.ts`: a list written
 * by hand here was nine of twelve, so the editor could not give a `caption` or a `footnote`
 * its own name and the page carried an English token instead (ADR-0077). A type this build
 * has no word for is still offered under its own name — never dropped, because dropping it
 * rewrites the block on the next save.
 */
export const BLOCK_TYPES = VOCABULARY_BLOCK_TYPES

export type BlockType = (typeof BLOCK_TYPES)[number]

/**
 * What each type is called on screen.
 *
 * The values are the machine's names and stay English — a select that renames them would
 * send a word the chunker has never heard of. A person reads «рисунок», not `figure`.
 */
export const BLOCK_TYPE_WORD: Record<string, string> = {
  text: 'текст',
  title: 'заголовок',
  list: 'список',
  table: 'таблица',
  figure: 'рисунок',
  formula: 'формула',
  header: 'шапка',
  footer: 'колонтитул',
  page_number: 'номер страницы',
  footnote: 'сноска',
  caption: 'подпись',
  other: 'прочее',
}

/** A block as the editor sees it: the reading, plus what the reader must not lose. */
/**
 * Whether the report has anything to say about this page.
 *
 * Two readers ask: the row above the text, which prints the reasons, and the page's own line,
 * which keeps the way in out of that row when the row would be empty. One answer, so a page
 * cannot be a task in one place and clean in the other.
 */
export function doubted(row: { reasons: readonly string[] } | undefined, empty: boolean): boolean {
  return row !== undefined || empty
}

export type DraftBlock = {
  id: string
  type: string
  text: string
  /** Geometry is carried, not edited: this screen corrects the reading, not the page. */
  bbox: BlockEdit['bbox']
  tables: PageBlock['tables']
}

export type PageDraft = {
  index: number
  width: number
  height: number
  revision: number
  blocks: DraftBlock[]
}

export function toDraft(page: Page, revision: number): PageDraft {
  return {
    index: page.index,
    width: page.width,
    height: page.height,
    revision,
    blocks: page.blocks.map((block) =>
      draftBlock({
        id: block.block_id,
        type: block.type,
        text: block.text,
        bbox: block.bbox,
        tables: block.tables,
      }),
    ),
  }
}

/**
 * One block as the editor holds it.
 *
 * The page read back carries a loose geometry list; the editor and the save want a
 * rectangle or nothing. This is also where text read out of a figure stops being a
 * `figure`: the chunker drops that type, so a line a person saved would index as nothing.
 */
export function draftBlock(block: {
  id: string
  type: string
  text: string
  bbox?: number[] | null
  tables?: PageBlock['tables']
}): DraftBlock {
  return {
    id: block.id,
    type: block.type,
    text: block.text,
    bbox: toBbox(block.bbox),
    tables: block.tables ?? [],
  }
}

/**
 * Move one block to another position, clamped to the page.
 *
 * Order is the one thing a person can fix that the machine cannot see at all: two columns
 * read as one line look like a sentence. Position, not direction, keeps the editor's two
 * arrow buttons from needing an undo stack of their own.
 */
export function moveBlock(draft: PageDraft, id: string, to: number): PageDraft {
  const from = draft.blocks.findIndex((block) => block.id === id)
  if (from < 0) return draft
  const target = Math.min(Math.max(to, 0), draft.blocks.length - 1)
  if (target === from) return draft
  const blocks = [...draft.blocks]
  const [block] = blocks.splice(from, 1)
  blocks.splice(target, 0, block!)
  return { ...draft, blocks }
}

export function setText(draft: PageDraft, id: string, text: string): PageDraft {
  return {
    ...draft,
    blocks: draft.blocks.map((block) => (block.id === id ? { ...block, text } : block)),
  }
}

export function setType(draft: PageDraft, id: string, type: string): PageDraft {
  return {
    ...draft,
    blocks: draft.blocks.map((block) => (block.id === id ? { ...block, type } : block)),
  }
}

/**
 * A table block as the grid left it: the cells, and the markup they are written as.
 *
 * Both travel because both are read. The store reads the cells; every other reader of the
 * page - the plain twin, the chunker, a citation window - reads the markup, and the server
 * rebuilds the cells from that markup and from nothing else, so a grid that updated one and
 * not the other would be dropped on the way in (ADR-0106).
 */
export function setTable(draft: PageDraft, id: string, rows: readonly TableRow[]): PageDraft {
  const markup = tableMarkup(rows)
  const table = toTable(rows)
  return {
    ...draft,
    blocks: draft.blocks.map((block) =>
      block.id === id
        ? {
            ...block,
            text: withTable(block.text, markup),
            // The block may carry more than one table: the grid owns the first, and the
            // rest are the tables the block already had.
            tables: [table, ...block.tables.slice(1)],
          }
        : block,
    ),
  }
}

/**
 * Put a line back on a page.
 *
 * An emptied page is not a dead end: the editor let the person remove every block, so it
 * must let them add one. The id is minted here because the server keeps the ids a version
 * brings and only invents them for text it has never seen.
 */
export function addBlock(draft: PageDraft, id: string, text = ''): PageDraft {
  return { ...draft, blocks: [...draft.blocks, { id, type: 'text', text, bbox: null, tables: [] }] }
}

/** Removing a block removes its text: a page without a block says less, in the open. */
export function removeBlock(draft: PageDraft, id: string): PageDraft {
  return { ...draft, blocks: draft.blocks.filter((block) => block.id !== id) }
}

/** Insert a recognized region block into draft in reading order by vertical coordinate (y0). */
export function insertRegionBlock(
  draft: PageDraft,
  id: string,
  type: string,
  text: string,
  box: { x0: number; y0: number; x1: number; y1: number },
): PageDraft {
  const newBlock = draftBlock({
    id,
    type,
    text,
    bbox: [box.x0, box.y0, box.x1, box.y1],
  })
  const insertIndex = draft.blocks.findIndex((b) => {
    if (!b.bbox || b.bbox[1] === undefined) return false
    return b.bbox[1] > box.y0
  })
  const updatedBlocks = [...draft.blocks]
  if (insertIndex === -1) {
    updatedBlocks.push(newBlock)
  } else {
    updatedBlocks.splice(insertIndex, 0, newBlock)
  }
  return { ...draft, blocks: updatedBlocks }
}

/**
 * Whether the draft would change the page.
 *
 * A type is compared with the page's own type list, not with a label: changing `header` to
 * `text` is what makes a running head survive the chunker, and a save that did nothing must
 * not claim a revision.
 */
export function isDirty(draft: PageDraft, page: Page): boolean {
  if (draft.blocks.length !== page.blocks.length) return true
  return draft.blocks.some((block, position) => {
    const original = page.blocks[position]
    if (!original) return true
    return original.text !== block.text || original.type !== block.type
  })
}

/**
 * Four numbers or nothing.
 *
 * The page the server reads back carries a loose list — geometry comes from OCR and may be
 * absent — while a page sent back for saving must be a rectangle. A length that is not four
 * is not a rectangle, so it is dropped rather than trimmed into a wrong box.
 */
function toBbox(bbox: number[] | null | undefined): BlockEdit['bbox'] {
  if (!bbox || bbox.length !== 4) return null
  const [left, top, right, bottom] = bbox as [number, number, number, number]
  return [left, top, right, bottom]
}

/**
 * The body a `PUT` sends: the page as it should be read, and the revision it was read at.
 *
 * Block ids are kept when they exist, so a corrected page still points at the same blocks a
 * citation resolved; the server mints ids only for text it has never seen.
 */
export function toLayoutBody(draft: PageDraft): PageLayoutBody {
  return {
    page: {
      index: draft.index,
      width: draft.width,
      height: draft.height,
      blocks: draft.blocks.map((block) => ({
        block_id: block.id,
        // The read endpoint types `type` loosely; the save endpoint names the closed list
        // the editor offers. The cast records that contract instead of guessing a new one.
        type: block.type as NonNullable<BlockEdit['type']>,
        // The editor only ever rewrites the markup; the server rebuilds the plain twin from
        // it, so the save payload does not carry one.
        text: block.text,
        bbox: block.bbox,
        tables: block.tables,
      })),
    },
    expected_revision: draft.revision,
  }
}
