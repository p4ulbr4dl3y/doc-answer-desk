import type { RefObject } from 'react'

import { ActionsMenu } from '@/components/ActionsMenu'
import { Confirm } from '@/components/Confirm'
import { Button } from '@/components/ui'
import { useCopy } from '@/hooks/useCopy'
import { fileName } from '@/lib/format'
import type { Panel } from '@/lib/popover'

import { OutlinePanel } from './Outline'
import { PageJumpForm } from './parts'
import type { OutlineItem } from '../hooks/useOutline'
import type { PageEditing } from './ReadingList'

type Anchor = { offset: number; width: number; panel: Panel }

/**
 * The document's own tools, on a strip of their own.
 *
 * A document is tens of thousands of pixels tall, and its tools — find, contents, pages,
 * actions — used to leave with the title. `sticky` is bounded by its parent, so tools
 * nested in a fifty-pixel header could only ever be fifty pixels of help. While the find bar
 * is open it is the one thing that sticks, so the two never stack into a second header.
 */
export function DocumentToolbar({
  comparing,
  searchOpen,
  onToggleSearch,
  outline,
  outlineCount,
  outlineOpen,
  onToggleOutline,
  outlineButtonRef,
  outlineAnchor,
  outlinePanelRef,
  outlinePanelMore,
  outlineBreak,
  outlineCurrent,
  outlineFilter,
  onOutlineFilter,
  showOutlineFilter,
  onJumpToBlock,
  jumpable,
  pagesOpen,
  onTogglePages,
  pagesButtonRef,
  pagesAnchor,
  pagesRef,
  pageCount,
  currentPage,
  onGoToPage,
  allowed,
  onLeave,
  onRename,
  onReread,
  onDelete,
  onReindex,
  reindexing,
  source,
  editing,
}: {
  comparing: boolean
  searchOpen: boolean
  onToggleSearch: () => void
  outline: OutlineItem[]
  /** The whole outline, not the filtered view: the button must survive a filter. */
  outlineCount: number
  outlineOpen: boolean
  onToggleOutline: () => void
  outlineButtonRef: RefObject<HTMLButtonElement | null>
  outlineAnchor: Anchor
  outlinePanelRef: RefObject<HTMLDivElement | null>
  outlinePanelMore: boolean
  outlineBreak: number
  outlineCurrent: string | null
  outlineFilter: string
  onOutlineFilter: (value: string) => void
  showOutlineFilter: boolean
  onJumpToBlock: (id: string) => void
  jumpable: boolean
  pagesOpen: boolean
  onTogglePages: () => void
  pagesButtonRef: RefObject<HTMLButtonElement | null>
  pagesAnchor: Anchor
  pagesRef: RefObject<HTMLDivElement | null>
  pageCount: number
  currentPage: number
  onGoToPage: (index: number) => void
  allowed: boolean
  onLeave: () => void
  onRename: () => void
  onReread: () => void
  onDelete: () => void
  /** Rebuild chunks from corrected pages (ADR-0044); only provided when corrections exist. */
  onReindex?: () => void
  /** Rebuild is in flight: disable menu item and show progress. */
  reindexing?: boolean
  /** The stored source line: its last segment is the file name copied from the menu. */
  source: string
  editing?: PageEditing
}) {
  const { state: copyState, copy } = useCopy()
  const file = fileName(source)
  const copyLabel =
    copyState === 'copied'
      ? 'Имя файла скопировано'
      : copyState === 'failed'
        ? 'Имя файла не скопировалось'
        : 'Копировать имя файла'

  return (
    <div
      data-sticky-chrome="true"
      className={`flex flex-wrap items-center justify-between gap-2 ${
        searchOpen
          ? ''
          : 'sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper px-1 py-2 md:top-14'
      }`}
    >
      <button
        type="button"
        onClick={onLeave}
        className="inline-flex min-h-11 items-center gap-1 text-caption text-ink-soft transition-colors can-hover:text-ink md:min-h-6"
      >
        <span aria-hidden="true">←</span> Назад
      </button>
      {/* `relative` here, so the popovers below hang from this row and not from the masthead. */}
      <div className="relative flex items-center gap-1">
        <Button
          variant="ghost"
          size="sm"
          aria-expanded={searchOpen}
          aria-label="В тексте — поиск по документу"
          title="Найти в тексте документа"
          onClick={onToggleSearch}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            className="size-4"
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="6.5" />
            <path d="m16 16 4.5 4.5" />
          </svg>
          <span className="hidden sm:inline">В тексте</span>
        </Button>
        {outlineCount > 1 ? (
          <Button
            ref={outlineButtonRef}
            variant="ghost"
            size="sm"
            aria-expanded={outlineOpen}
            aria-label="Содержание"
            onClick={onToggleOutline}
            className={comparing ? '' : 'xl:hidden'}
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              className="size-4"
              aria-hidden="true"
            >
              <path d="M4 6h16M4 12h16M4 18h10" />
            </svg>
            <span className="hidden sm:inline">Содержание</span>
          </Button>
        ) : null}
        {jumpable ? (
          <Button
            ref={pagesButtonRef}
            variant="ghost"
            size="sm"
            aria-expanded={pagesOpen}
            onClick={onTogglePages}
          >
            Страницы
            <svg
              viewBox="0 0 12 8"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className={`size-3 transition-transform duration-150 ease-out-quick ${
                pagesOpen ? 'rotate-180' : ''
              }`}
            >
              <path d="M1 1.5 6 6.5l5-5" />
            </svg>
          </Button>
        ) : null}
        {editing && editing.editing !== null ? (
          <div className="flex items-center gap-1.5">
            <Button
              size="sm"
              onClick={editing.onSaveCurrent}
              disabled={!editing.isDirty || editing.saving}
              title="Сохранить страницу (⌘Enter)"
              data-layout-save
            >
              {editing.saving ? 'Сохраняю…' : 'Сохранить'}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={editing.onCancel}
              disabled={editing.saving}
              title="Закрыть режим правки"
              data-layout-cancel
            >
              {editing.isDirty ? 'Отменить правку' : 'Закрыть'}
            </Button>
            {(editing.correctionsByPage.get(editing.editing)?.revision ?? 0) > 0 ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={async () => {
                  await editing.onRestore(editing.editing!)?.()
                }}
                disabled={editing.restoring}
                title="Вернуть машинную разметку"
                className="hidden md:inline-flex text-caption text-ink-soft"
              >
                Вернуть разметку
              </Button>
            ) : !editing.isDirty ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={async () => {
                  await editing.onReread(editing.editing!)()
                  editing.onCancel()
                }}
                disabled={editing.rereading}
                title={editing.rereadTitle}
                className="hidden md:inline-flex text-caption text-ink-soft"
              >
                {editing.rereading ? 'Читаю…' : editing.rereadLabel}
              </Button>
            ) : null}
          </div>
        ) : allowed && editing ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => editing.onOpenEditor(currentPage)}
            title={`Правка страницы ${currentPage + 1}`}
          >
            Правка
          </Button>
        ) : null}
        <ActionsMenu
          label="Действия с документом"
          items={[
            ...(editing && editing.editing !== null
              ? [
                  ...((editing.correctionsByPage.get(editing.editing)?.revision ?? 0) > 0
                    ? [
                        {
                          label: 'Вернуть машинную разметку страницы',
                          onSelect: async () => {
                            await editing.onRestore(editing.editing!)?.()
                          },
                        },
                      ]
                    : !editing.isDirty && !editing.rereading
                      ? [
                          {
                            label: `${editing.rereadLabel}: эта страница`,
                            onSelect: async () => {
                              await editing.onReread(editing.editing!)()
                              editing.onCancel()
                            },
                          },
                        ]
                      : []),
                ]
              : []),
            { label: 'Печать', onSelect: () => window.print() },
            ...(file ? [{ label: copyLabel, onSelect: () => void copy(file) }] : []),
            ...(allowed
              ? [
                  { label: 'Переименовать', onSelect: onRename },
                  {
                    // The engine is not always the same engine: a page read badly by an
                    // old one is repaired by reading it again, and this is the whole
                    // document at once (ADR-0044). Rare, so it lives in the menu.
                    label: 'Распознать заново',
                    onSelect: onReread,
                  },
                  ...(onReindex
                    ? [
                        {
                          label: reindexing ? 'Пересобираю фрагменты…' : 'Пересобрать фрагменты',
                          disabled: reindexing,
                          onSelect: onReindex,
                        },
                      ]
                    : []),
                  { label: 'Удалить документ', danger: true, onSelect: onDelete },
                ]
              : []),
          ]}
        />
        {pagesOpen && jumpable ? (
          <div
            ref={pagesRef}
            style={{
              right: pagesAnchor.offset,
              maxHeight: pagesAnchor.panel.size || undefined,
            }}
            /* As wide as the form inside it, not as wide as a panel may be: one line
               («Страница · 1 · из 36») and one act need 200 px, and 320 left a third of
               the surface empty on both sides of the only thing it holds. */
            className="absolute top-full z-20 mt-2 w-auto max-w-[calc(100vw-2rem)] overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-3 shadow-pop"
          >
            <PageJumpForm
              current={currentPage}
              pageCount={pageCount}
              onSubmit={(index) => {
                onGoToPage(index)
              }}
            />
          </div>
        ) : null}
        {outlineOpen && outlineCount > 1 ? (
          <div
            ref={outlinePanelRef}
            style={{
              right: outlineAnchor.offset,
              width: outlineAnchor.width,
              maxHeight: outlineAnchor.panel.size || undefined,
            }}
            className={`absolute top-full z-20 mt-2 overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-2 shadow-pop ${
              comparing ? '' : 'xl:hidden'
            } ${outlinePanelMore ? 'scroll-shade' : ''}`}
          >
            <OutlinePanel
              items={outline}
              current={outlineCurrent}
              breakSize={outlineBreak}
              filter={outlineFilter}
              onFilter={onOutlineFilter}
              showFilter={showOutlineFilter}
              onJump={onJumpToBlock}
            />
          </div>
        ) : null}
      </div>
      <span role="status" className="sr-only">
        {copyState === 'copied'
          ? 'Имя файла скопировано'
          : copyState === 'failed'
            ? 'Имя файла не скопировалось'
            : ''}
      </span>
      {editing?.leaveGuard ? (
        <Confirm
          question="Уйти без сохранения правок? Изменения пропадут — без возврата."
          confirmLabel="Уйти"
          cancelLabel="Остаться"
          onConfirm={editing.leaveGuard.confirm}
          onCancel={editing.leaveGuard.cancel}
          className="w-full border-t border-rule pt-2"
        />
      ) : null}
    </div>
  )
}
