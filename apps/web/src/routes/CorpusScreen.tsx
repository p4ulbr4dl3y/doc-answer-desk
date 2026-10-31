import { Link, useNavigate, useSearch } from '@tanstack/react-router'

import { useDocuments } from '@/api/queries'
import { Button, Card, EmptyState, ErrorNotice, Spinner } from '@/components/ui'
import { chunksLabel, documentName, pageLabel, shortId } from '@/lib/format'
import { MAX_PAGE_SIZE } from '@/lib/search'

const PAGE_SIZES = [25, 50, 100, MAX_PAGE_SIZE]

export function CorpusScreen() {
  const search = useSearch({ from: '/corpus' })
  const navigate = useNavigate()
  const documents = useDocuments(search.after, search.limit)

  function go(after?: string) {
    void navigate({ to: '/corpus', search: { limit: search.limit, after } })
  }

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Корпус</h1>
          <p className="mt-1 text-sm text-neutral-600">
            Документы, доступные поиску. Имя - то, что вернул коннектор; серый код - идентификатор
            для фильтра.
          </p>
        </div>
        {documents.data ? (
          <p className="text-sm text-neutral-600">
            показано {documents.data.documents.length} из {documents.data.total}
          </p>
        ) : null}
      </header>

      <Card
        title={documents.data ? `namespace ${documents.data.namespace}` : 'Документы'}
        actions={
          <div className="flex items-center gap-2">
            <label className="text-xs text-neutral-500" htmlFor="page-size">
              на странице
            </label>
            <select
              id="page-size"
              value={search.limit}
              onChange={(event) =>
                void navigate({ to: '/corpus', search: { limit: Number(event.target.value) } })
              }
              className="rounded-md border border-neutral-300 bg-white px-2 py-1 text-xs"
            >
              {PAGE_SIZES.map((size) => (
                <option key={size} value={size}>
                  {size}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {documents.isPending ? (
          <div className="px-4 py-8">
            <Spinner label="Загружаю документы…" />
          </div>
        ) : null}

        {documents.isError ? (
          <div className="px-4 py-4">
            <ErrorNotice
              error={documents.error}
              title="Корпус не загрузился"
              onRetry={() => void documents.refetch()}
            />
          </div>
        ) : null}

        {documents.data ? (
          documents.data.documents.length === 0 ? (
            <EmptyState
              title="Корпус пуст"
              action={
                <Link to="/queue" className="text-sm font-medium text-sky-800 hover:underline">
                  Перейти к индексации
                </Link>
              }
            >
              Ни одного документа: сначала проиндексируйте источники.
            </EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-neutral-200 text-xs uppercase tracking-wide text-neutral-500">
                  <tr>
                    <th className="px-4 py-2 font-medium">документ</th>
                    <th className="px-4 py-2 font-medium">страницы</th>
                    <th className="px-4 py-2 font-medium">фрагменты</th>
                    <th className="px-4 py-2 font-medium">id</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-neutral-100">
                  {documents.data.documents.map((document) => (
                    <tr key={document.document_id} className="hover:bg-neutral-50">
                      <td className="max-w-[28rem] px-4 py-3">
                        <Link
                          to="/corpus/$documentId"
                          params={{ documentId: document.document_id }}
                          search={{ page_from: document.page_from, page_to: document.page_from }}
                          className="block truncate font-medium text-sky-900 underline-offset-2 hover:underline"
                          title={documentName(document.source, document.document_id)}
                        >
                          {documentName(document.source, document.document_id)}
                        </Link>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3 text-neutral-600">
                        {pageLabel(document.page_from, document.page_to)}
                      </td>
                      <td className="whitespace-nowrap px-4 py-3 text-neutral-600">
                        {chunksLabel(document.chunks)}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-neutral-500">
                        {shortId(document.document_id, 12)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : null}

        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-200 px-4 py-3">
          <Button variant="ghost" size="sm" onClick={() => go()} disabled={!search.after}>
            На начало
          </Button>
          <div className="flex items-center gap-2">
            {documents.isFetching && !documents.isPending ? <Spinner label="Обновляю…" /> : null}
            <Button
              variant="secondary"
              size="sm"
              onClick={() => go(documents.data?.next_after ?? undefined)}
              disabled={!documents.data?.next_after || documents.isFetching}
            >
              Дальше
            </Button>
          </div>
        </footer>
      </Card>
    </div>
  )
}
