import type { ReactNode, RefObject } from 'react'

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
  findBar,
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
  findBar?: ReactNode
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

  const isEditing = Boolean(editing && editing.editing !== null)
  const hasRevision = Boolean(
    isEditing && (editing!.correctionsByPage.get(editing!.editing!)?.revision ?? 0) > 0,
  )
  const onRestoreCurrent = () => void editing?.onRestore(editing.editing!)?.()
  const onRereadCurrent = async () => {
    await editing?.onReread(editing.editing!)()
    editing?.onCancel()
  }

  const restoreOrReread = hasRevision ? (
    <Button
      variant="ghost"
      size="sm"
      onClick={onRestoreCurrent}
      disabled={editing?.restoring}
      title="Вернуть машинную разметку страницы"
      className="text-caption text-ink-soft"
    >
      Вернуть разметку
    </Button>
  ) : editing && !editing.isDirty ? (
    <Button
      variant="ghost"
      size="sm"
      onClick={onRereadCurrent}
      disabled={editing.rereading}
      title={editing.rereadTitle ?? 'Распознать эту страницу заново с помощью OCR'}
      className="text-caption text-ink-soft"
    >
      {editing.rereading ? 'Читаю…' : (editing.rereadLabel ?? 'Распознать заново')}
    </Button>
  ) : null

  const cancelBtn = editing ? (
    <Button
      variant="ghost"
      size="sm"
      onClick={editing.onCancel}
      disabled={editing.saving}
      title={editing.isDirty ? 'Отменить несохранённые изменения' : 'Закрыть режим правки'}
      data-layout-cancel
    >
      {editing.isDirty ? 'Отменить' : 'Закрыть'}
    </Button>
  ) : null

  const saveBtn = editing ? (
    <Button
      size="sm"
      onClick={editing.onSaveCurrent}
      disabled={!editing.isDirty || editing.saving}
      title="Сохранить страницу (⌘Enter)"
      data-layout-save
    >
      {editing.saving ? 'Сохраняю…' : 'Сохранить'}
    </Button>
  ) : null

  const searchControl =
    searchOpen && findBar ? (
      findBar
    ) : (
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
    )

  return (
    <div
      data-sticky-chrome="true"
      className="sticky top-[env(safe-area-inset-top)] z-10 -mx-1 bg-paper px-1 py-1.5 sm:px-2 md:top-14"
    >
      <div className="flex min-w-0 items-center justify-between gap-1.5 py-1 sm:gap-2 md:py-0.5">
        <button
          type="button"
          onClick={onLeave}
          aria-label="Назад"
          title="Назад к списку документов"
          className="inline-flex min-h-11 shrink-0 items-center gap-1 px-1 text-caption text-ink-soft transition-colors can-hover:text-ink md:min-h-6"
        >
          <span aria-hidden="true">←</span>
          <span
            className={comparing ? 'hidden' : searchOpen ? 'hidden lg:inline' : 'hidden md:inline'}
          >
            Назад
          </span>
        </button>
        {/* `relative` here, so the popovers below hang from this row and not from the masthead. */}
        <div className="relative flex min-w-0 items-center gap-1">
          {searchControl}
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
                className={`size-3 transition-transform duration-150 ease-out-quick ${pagesOpen ? 'rotate-180' : ''}`}
              >
                <path d="M1 1.5 6 6.5l5-5" />
              </svg>
            </Button>
          ) : null}
          {allowed && editing && !isEditing ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => editing.onOpenEditor(currentPage)}
              title={`Правка страницы ${currentPage + 1}`}
            >
              Правка
            </Button>
          ) : null}
          {isEditing && (
            <div className="hidden items-center gap-1.5 md:flex">
              {restoreOrReread}
              {cancelBtn}
              {saveBtn}
            </div>
          )}
          <ActionsMenu
            label="Действия с документом"
            items={[
              ...(isEditing && editing
                ? [
                    ...(hasRevision
                      ? [
                          {
                            label: 'Вернуть машинную разметку страницы',
                            onSelect: onRestoreCurrent,
                          },
                        ]
                      : !editing.isDirty && !editing.rereading
                        ? [
                            {
                              label: `${editing.rereadLabel ?? 'Распознать заново'}: эта страница`,
                              onSelect: onRereadCurrent,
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
              <PageJumpForm current={currentPage} pageCount={pageCount} onSubmit={onGoToPage} />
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
      </div>
      {isEditing ? (
        <div
          data-editing-bar="true"
          className="mt-2 flex min-w-0 items-center justify-between gap-2 border-t border-rule pt-2 md:hidden"
        >
          {cancelBtn}
          <div className="flex items-center gap-1.5">
            {restoreOrReread}
            {saveBtn}
          </div>
        </div>
      ) : null}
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
