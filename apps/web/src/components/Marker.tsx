import { Fragment } from 'react'

import { highlight } from '@/lib/document'

/**
 * The query's own words in a block. A wash, not a stroke: one hit on a page is the current
 * one and takes the full marker, the rest are where the word also appears.
 */
export function Text({ value, query }: { value: string; query: string }) {
  const segments = highlight(value, query)
  return (
    <>
      {segments.map((segment, index) =>
        segment.hit ? (
          <mark key={index} data-hit="true" className="marker-soft px-0.5 text-inherit">
            {segment.text}
          </mark>
        ) : (
          <Fragment key={index}>{segment.text}</Fragment>
        ),
      )}
    </>
  )
}
