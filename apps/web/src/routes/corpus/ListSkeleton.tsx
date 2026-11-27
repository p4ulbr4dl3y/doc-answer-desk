/**
 * The shape of the corpus card while the list is still loading: the 65px header row (with
 * the select-all checkbox slot and a bar where the count sits) and six 73px rows at the
 * same 16px inset, so rows do not jump down when the response lands. Flat bars, no
 * shimmer: a gradient here reads as a loading screen.
 */
export function PendingHeaderCheck() {
  return (
    <span
      aria-hidden="true"
      data-corpus-header-placeholder="true"
      className="flex size-11 shrink-0 items-center justify-center"
    >
      <span className="size-4 rounded-control bg-rule/60" />
    </span>
  )
}

export function PendingHeaderTitle() {
  return <span aria-hidden="true" className="mr-auto h-4 w-28 rounded-control bg-rule/60" />
}

export function ListSkeleton() {
  return (
    <ul aria-hidden="true" className="divide-y divide-rule">
      {Array.from({ length: 6 }, (_, index) => (
        <li key={index} className="flex items-start gap-3 px-4 py-3.5">
          <span className="flex size-11 shrink-0 items-start justify-center pt-1">
            <span className="size-4 rounded-control bg-rule/60" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="h-5 w-[min(100%,20rem)] rounded-control bg-rule/60" />
            <div className="mt-1 h-4 w-[min(100%,28rem)] rounded-control bg-rule/40" />
          </div>
        </li>
      ))}
    </ul>
  )
}
