import type { ReactNode, RefObject } from 'react'

import { ActionsMenu } from '@/components/ActionsMenu'
import { Confirm } from '@/components/Confirm'
import { Icon } from '@/components/icons'
import { Button, IconButton } from '@/components/ui'
import { useCopy } from '@/hooks/useCopy'
import type { Panel } from '@/lib/popover'

import { editingActions } from './editingActions'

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
  findDeadEnd,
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
  canAsk,
  onAsk,
  originalAvailable,
  downloading,
  onDownload,
  editing,
}: {
  comparing: boolean
  searchOpen: boolean
  onToggleSearch: () => void
  findBar?: ReactNode
  /**
   * The document had no answer to the word. The way out is a row of its own under the
   * strip: inside the capsule a word button took the field's own width on a phone
   * (ADR-0109).
   */
  findDeadEnd?: { onSearchAll: () => void; windowed?: boolean }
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
  /** Asking is its own right: a token that may read may still be unable to ask. */
  canAsk: boolean
  /** The open document becomes the question's scope (`/?docs=<id>`, ADR-0109). */
  onAsk: () => void
  /** Only a PDF or a raster can be handed back; anything else the server refuses. */
  originalAvailable: boolean
  downloading: boolean
  onDownload: () => void
  editing?: PageEditing
}) {
  const actions = editingActions(editing)
  const { isEditing, restoreOrReread, cancel: cancelBtn, save: saveBtn } = actions
  // The address already carries the place: the page, the window, the cited blocks and the
  // view (ADR-0030). Copying it is the whole of «поделиться» — no second state to invent.
  const { state: copyState, copy } = useCopy(String(currentPage))
  const copyLabel =
    copyState === 'copied'
      ? 'Ссылка скопирована'
      : copyState === 'failed'
        ? 'Ссылка не скопировалась'
        : 'Скопировать ссылку'

  const searchControl =
    searchOpen && findBar ? (
      findBar
    ) : (
      <IconButton
        aria-expanded={searchOpen}
        icon="search"
        label="Найти в тексте документа"
        onClick={onToggleSearch}
      />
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
        <div className="relative flex min-w-0 flex-1 items-center justify-end gap-1">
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
              <Icon name="outline" />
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
              /* While the capsule is open on a phone the row is the search's: «Страницы»
                 and the pencil left the query field zero pixels of its own (ADR-0109). */
              className={searchOpen ? 'max-md:hidden' : ''}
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
            <IconButton
              icon="pencil"
              label={`Правка страницы ${currentPage + 1}`}
              onClick={() => editing.onOpenEditor(currentPage)}
              className={searchOpen ? 'max-md:hidden' : ''}
            />
          ) : null}
          {isEditing && (
            <div className={`hidden items-center gap-1.5 ${searchOpen ? 'lg:flex' : 'md:flex'}`}>
              {restoreOrReread}
              {cancelBtn}
              {saveBtn}
            </div>
          )}
          <ActionsMenu
            label="Действия с документом"
            items={[
              ...actions.menu,
              ...(canAsk ? [{ label: 'Спросить по документу', onSelect: onAsk }] : []),
              ...(originalAvailable
                ? [
                    {
                      label: downloading ? 'Скачиваю…' : 'Скачать оригинал',
                      onSelect: onDownload,
                      disabled: downloading,
                    },
                  ]
                : []),
              { label: copyLabel, onSelect: () => void copy(window.location.href) },
              ...(allowed
                ? [
                    { label: 'Переименовать', onSelect: onRename },
                    {
                      label: 'Распознать заново',
                      onSelect: onReread,
                    },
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
              className={`absolute z-20 w-auto max-w-[calc(100vw-2rem)] overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-3 shadow-pop ${
                pagesAnchor.panel.side === 'up' ? 'bottom-full mb-2' : 'top-full mt-2'
              }`}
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
              className={`absolute z-20 overflow-y-auto rounded-panel border border-rule-strong bg-sheet p-2 shadow-pop ${
                outlineAnchor.panel.side === 'up' ? 'bottom-full mb-2' : 'top-full mt-2'
              } ${comparing ? '' : 'xl:hidden'} ${outlinePanelMore ? 'scroll-shade' : ''}`}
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
          className={`mt-2 flex min-w-0 items-center justify-between gap-2 border-t border-rule pt-2 ${
            searchOpen ? 'lg:hidden' : 'md:hidden'
          }`}
        >
          {cancelBtn}
          <div className="flex items-center gap-1.5">
            {restoreOrReread}
            {saveBtn}
          </div>
        </div>
      ) : null}
      {searchOpen && findDeadEnd ? (
        <div className="flex flex-wrap items-center gap-2 pb-1 pt-1.5 text-caption text-ink-soft">
          {/* The capsule printed this itself and lost its field to it on a phone; the row
              says it once, out loud, and the button beside it is the way out. A window is
              not the document: the count stops at the loaded pages (ADR-0102). */}
          <span role="status">
            {findDeadEnd.windowed
              ? 'На показанных страницах совпадений нет.'
              : 'В этом документе совпадений нет.'}
          </span>
          <Button variant="secondary" size="sm" onClick={findDeadEnd.onSearchAll}>
            Искать во всех документах
          </Button>
        </div>
      ) : null}
      {/* A copy that did not happen must say so to a reader who cannot see the menu. */}
      <span role="status" className="sr-only">
        {copyState === 'copied'
          ? 'Ссылка скопирована'
          : copyState === 'failed'
            ? 'Ссылка не скопировалась'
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
