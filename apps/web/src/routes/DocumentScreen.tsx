import { useNavigate, useParams, useRouter, useSearch } from '@tanstack/react-router'

import { can, useMe } from '@/api/queries'
import { Button, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { DocumentErrors, ReviewCard, ScanBar } from '@/features/document/components/DocumentNotices'
import { DocumentHeader } from '@/features/document/components/DocumentHeader'
import { DocumentFind } from '@/features/document/components/DocumentFind'
import { WindowNav } from '@/features/document/components/FindBar'
import { DocumentToolbar } from '@/features/document/components/DocumentToolbar'
import { OutlineRail } from '@/features/document/components/Outline'
import { ReadingList } from '@/features/document/components/ReadingList'
import { SplitPanes } from '@/features/document/components/SplitPanes'
import { useDocumentActions } from '@/features/document/hooks/useDocumentActions'
import { useDocumentFind } from '@/features/document/hooks/useDocumentFind'
import { useDocumentNav } from '@/features/document/hooks/useDocumentNav'
import { useDocumentPages } from '@/features/document/hooks/useDocumentPages'
import { useDocumentPanels } from '@/features/document/hooks/useDocumentPanels'
import { useDocumentPanes } from '@/features/document/hooks/useDocumentPanes'
import { useOutlineItems, useOutlineReadingLine } from '@/features/document/hooks/useOutline'
import { usePageEditing } from '@/features/document/hooks/usePageEditing'
import { usePageEditor } from '@/features/document/hooks/usePageEditor'
import { usePageTitle } from '@/hooks/usePageTitle'
import { nextDoubtful } from '@/lib/review'
import { CORPUS_PAGE_SIZE } from '@/lib/search'

/**
 * One document, read.
 *
 * The route composes: it names the document, wires the hooks and lays out the head, the
 * tools and the reading. The behaviour that survives only in tests lives in
 * `features/document` — the panes, the outline, the find, the editor — and the arithmetic
 * in `lib/panes`, so this file stays a description of the screen rather than its machinery.
 */
export function DocumentScreen() {
  const { documentId } = useParams({ from: '/corpus/$documentId' })
  const search = useSearch({ from: '/corpus/$documentId' })
  const navigate = useNavigate()
  const router = useRouter()

  const me = useMe()
  const allowed = can(me.data, 'ingest')
  const canAsk = can(me.data, 'ask')

  const document = useDocumentPages({ documentId, from: search.page_from, to: search.page_to })
  const {
    pages,
    review,
    title,
    canonical,
    corrections,
    correctedCount,
    correctionsByPage,
    pageCount,
    multiPage,
    jumpable,
    source,
    subtitle,
    fromFile,
    rasterProbe,
    scanAvailable,
    scanPending,
    rasterBroken,
    originalAvailable,
  } = document

  const windowed = search.page_from !== undefined && search.page_to !== undefined

  const editor = usePageEditor({
    documentId,
    correctionsByPage,
    refetchReview: () => void review.refetch(),
  })
  const find = useDocumentFind(document.blocks, windowed)
  const panes = useDocumentPanes(documentId, canonical, scanAvailable, search.view, navigate)
  const panels = useDocumentPanels()
  const nav = useDocumentNav({
    documentId,
    navigate,
    pageFrom: search.page_from,
    pageTo: search.page_to,
    pageCount,
    windowed,
    pagesError: pages.isError,
    pagesData: pages.data,
    blocks: search.blocks,
    canGoBack: () => router.history.canGoBack(),
    onBack: () => router.history.back(),
  })
  const actions = useDocumentActions({
    documentId,
    title,
    fileName: source,
    onDeleted: () => navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } }),
  })
  const outline = useOutlineItems(canonical, title)
  const rail = useOutlineReadingLine({
    outline: outline.outline,
    shownOutline: outline.shownOutline,
    comparing: panes.comparing,
    outlineOpen: panels.outlineOpen,
    listRef: panes.listRef,
    outlinePanelRef: panels.outlinePanelRef,
  })

  const mode = panes.viewMode
  // «Не найдено» is where the work stops: the same word over the corpus is the way out.
  const findDeadEnd = find.query.trim().length >= 2 && find.hits === 0
  // The report's next page — only for a token that may correct, and never over an open
  // draft: the page a person is typing is worth more than the next one in the queue
  // (ADR-0109).
  const nextReview =
    allowed && editor.editing === null ? nextDoubtful(corrections, rail.currentPage) : null

  usePageTitle(title || 'Документ')

  // One object because both readings of a page — the column and the split — need exactly
  // the same bookkeeping, and two copies of it would drift.
  const editing = usePageEditing({
    allowed,
    documentId,
    editor,
    correctionsByPage,
    find,
    citedBlocks: search.blocks,
    mode,
    scanAvailable,
    onModeChange: panes.setViewMode,
  })

  // A document that is not there is a verdict, not a screen. It used to render the whole
  // apparatus around nothing: a title («Документ без названия») that named a document the
  // next paragraph said did not exist, a tools strip whose every button acted on a text
  // that was not in the DOM, and an empty state in a card. None of that is furniture the
  // reader can use, so none of it is drawn; the way out is the one thing offered.
  if (!windowed && pages.data && canonical.length === 0) {
    return (
      <div className="mx-auto w-full max-w-2xl">
        {/* The verdict is the screen, so it is also the page's heading: a screen with no
            `h1` is a screen a screen reader cannot name. */}
        <h1 className="sr-only">Документ не найден</h1>
        <EmptyState
          title="Документ не найден"
          action={
            <Button
              variant="secondary"
              onClick={() => void navigate({ to: '/corpus', search: { limit: CORPUS_PAGE_SIZE } })}
            >
              К документам
            </Button>
          }
        >
          Ссылка могла устареть: такого документа больше нет.
        </EmptyState>
      </div>
    )
  }

  return (
    <div className="relative mx-auto w-full max-w-6xl space-y-4">
      {/*
        A 168-page document is 600 tab stops of page furniture; the first thing a keyboard
        meets should be the text, not the header, the outline and the page toolbars.
      */}
      <a
        href="#doc-start"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-30 focus:rounded-control focus:bg-ink focus:px-3 focus:py-2 focus:text-small focus:text-sheet"
      >
        К документу
      </a>

      <DocumentToolbar
        comparing={panes.comparing}
        searchOpen={find.searchOpen}
        onToggleSearch={find.toggle}
        outline={outline.shownOutline}
        outlineCount={outline.outline.length}
        outlineOpen={panels.outlineOpen}
        onToggleOutline={() => {
          panels.setPagesOpen(false)
          panels.setOutlineOpen(!panels.outlineOpen)
        }}
        outlineButtonRef={panels.outlineButtonRef}
        outlineAnchor={panels.outlineAnchor}
        outlinePanelRef={panels.outlinePanelRef}
        outlinePanelMore={rail.outlinePanelMore}
        outlineBreak={outline.outlineBreak}
        outlineCurrent={rail.outlineCurrent}
        outlineFilter={outline.outlineFilter}
        onOutlineFilter={outline.setOutlineFilter}
        showOutlineFilter={outline.showOutlineFilter}
        onJumpToBlock={(id) => {
          panels.setOutlineOpen(false)
          rail.jumpToBlock(id)
        }}
        jumpable={jumpable}
        pagesOpen={panels.pagesOpen}
        onTogglePages={() => {
          panels.setOutlineOpen(false)
          panels.setPagesOpen(!panels.pagesOpen)
        }}
        pagesButtonRef={panels.pagesButtonRef}
        pagesAnchor={panels.pagesAnchor}
        pagesRef={panels.pagesRef}
        pageCount={pageCount}
        currentPage={rail.currentPage}
        onGoToPage={(index) => (panels.setPagesOpen(false), nav.goToPage(index))}
        allowed={allowed}
        onLeave={nav.leave}
        onRename={actions.startRename}
        onReread={() => actions.setConfirmReread(true)}
        onDelete={() => actions.setConfirmDelete(true)}
        canAsk={canAsk}
        onAsk={() => void navigate({ to: '/', search: { docs: [documentId] } })}
        originalAvailable={originalAvailable}
        downloading={actions.downloading}
        onDownload={() => void actions.downloadOriginal()}
        editing={editing}
        findDeadEnd={
          findDeadEnd
            ? {
                windowed,
                onSearchAll: () => void navigate({ to: '/search', search: { q: find.query } }),
              }
            : undefined
        }
        findBar={<DocumentFind find={find} deadEnd={findDeadEnd} />}
      />

      {/* Keep the document head, notices, scan bar, review card, and reading sheets inside
          one column so they share the exact horizontal center even when the outline rail sits
          beside them; when comparing side-by-side the outline hides and `flex-1` fills the
          full container width. */}
      <div className="flex items-start gap-8">
        <div className="min-w-0 flex-1 space-y-4">
          <div className="mx-auto w-full max-w-sheet">
            <DocumentHeader
              title={title}
              source={source}
              subtitle={subtitle}
              fromFile={fromFile}
              correctedCount={correctedCount}
              actions={actions}
            />
          </div>

          <div className="mx-auto w-full max-w-sheet">
            <DocumentErrors
              renameError={actions.renameError}
              deleteError={actions.deleteError}
              rereadError={actions.rereadError}
              downloadError={actions.downloadError}
            />
            {editor.reindexError ? (
              <ErrorNotice
                error={editor.reindexError}
                title="Правка сохранена, но поиск не обновился"
                onRetry={editor.retryReindex}
              />
            ) : null}
          </div>

          {windowed && multiPage && canonical.length > 0 ? (
            <div className="mx-auto w-full max-w-sheet">
              <WindowNav
                from={search.page_from ?? 0}
                to={search.page_to ?? 0}
                pageCount={pageCount}
                span={nav.span}
                onShift={nav.shift}
                onShowAll={() => nav.open({})}
              />
            </div>
          ) : null}

          {canonical.length > 0 ? (
            <ScanBar
              comparing={panes.comparing}
              scanAvailable={scanAvailable}
              scanPending={scanPending}
              rasterBroken={rasterBroken}
              mode={mode}
              onModeChange={panes.setViewMode}
              onRetry={() => void rasterProbe.refetch()}
            />
          ) : null}

          {/* The whole document only: a window of it would understate the count it prints. */}
          {!windowed && pages.data && pages.data.pages.length > 0 ? (
            <ReviewCard
              pages={corrections}
              corrected={correctedCount}
              onGoToPage={nav.goToPage}
              next={nextReview}
              onReview={(index) => {
                nav.goToPage(index)
                editor.openEditor(index)
              }}
              reindexing={editor.reindexing}
            />
          ) : null}

          {pages.isPending ? <Spinner label="Загружаю документ…" /> : null}

          {pages.isError ? (
            <div className="space-y-2">
              <ErrorNotice
                error={pages.error}
                title="Документ не загрузился"
                onRetry={() => void pages.refetch()}
              />
            </div>
          ) : null}

          {pages.data ? (
            canonical.length === 0 ? (
              /* Only a window can be here: a document that is not there left the screen
                 above. The verdict stands on the page, not in a card. */
              <EmptyState
                title="В этом диапазоне нет страниц"
                action={
                  <Button variant="secondary" size="sm" onClick={() => nav.open({})}>
                    Показать весь документ
                  </Button>
                }
              >
                Возможно, страницы за пределами документа, или он был обновлён.
              </EmptyState>
            ) : panes.comparing ? (
              <SplitPanes
                pages={canonical}
                multiPage={multiPage}
                editing={editing}
                title={title}
                documentId={documentId}
                activeBlockIds={panes.activeBlockIds}
                region={editor.region}
                regionBusy={editor.recognizing}
                regionError={editor.recognizeError}
                regionTexts={
                  editor.recognizing
                    ? []
                    : (editor.recognizeData?.blocks ?? []).map((block) => block.text)
                }
                splitRef={panes.splitRef}
                textPaneRef={panes.textPaneRef}
                scanPaneRef={panes.scanPaneRef}
                paneRoom={panes.paneRoom}
                paneCancel={panes.paneCancel}
                splitRatio={panes.splitRatio}
                columnRatio={panes.columnRatio}
                rowDivider={panes.rowDivider}
                columnDivider={panes.columnDivider}
                textMore={panes.textMore}
                scanMore={panes.scanMore}
                minSplit={panes.MIN_SPLIT}
                maxSplit={panes.MAX_SPLIT}
                onExit={() => panes.setViewMode('text')}
                onReadRegion={editor.readRegion}
                onDismissRegion={editor.dismissRegion}
              />
            ) : (
              <ReadingList
                pages={canonical}
                multiPage={multiPage}
                editing={editing}
                listRef={panes.listRef}
              />
            )
          ) : null}
        </div>

        {outline.outline.length > 1 && !panes.comparing ? (
          <OutlineRail
            items={outline.shownOutline}
            current={rail.outlineCurrent}
            breakSize={outline.outlineBreak}
            filter={outline.outlineFilter}
            onFilter={outline.setOutlineFilter}
            showFilter={outline.showOutlineFilter}
            onJump={rail.jumpToBlock}
            active={rail.outlineActive}
            setActive={rail.setOutlineActive}
            boxRef={rail.outlineBoxRef}
            rowRef={rail.outlineRowRef}
            itemRefs={rail.outlineRefs}
            more={rail.outlineMore}
          />
        ) : null}
      </div>
    </div>
  )
}
