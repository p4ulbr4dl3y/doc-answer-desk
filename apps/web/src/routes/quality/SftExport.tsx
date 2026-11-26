import { client, send } from '@/api/client'
import { saveAs } from '@/lib/download'
import { describeError } from '@/lib/errors'
import { useState } from 'react'

import { Button } from '@/components/ui'

/** The name the server puts in `Content-Disposition`; the browser is told the same one. */
const FILE_NAME = 'quality-service-sft.jsonl'

/**
 * The published rulings as a training set, in a file.
 *
 * The bytes are fetched with the token like every other protected byte (ADR-0034): a bare
 * `<a download>` cannot carry the bearer header, so the route answered `401` through the
 * proxy and the browser saved an error page as `.jsonl`. A link that lies about delivering
 * a file is worse than a button that admits it is a request — so this is the button, and a
 * refusal is printed beside it rather than swallowed.
 */
export function SftExport() {
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  async function download() {
    if (busy) return
    setBusy(true)
    setFailure(null)
    try {
      const blob = await send(client.GET('/v1/quality-tickets/export-sft', { parseAs: 'blob' }))
      saveAs(blob, FILE_NAME)
    } catch (cause) {
      setFailure(describeError(cause))
    } finally {
      setBusy(false)
    }
  }

  return (
    // One control in the screen's head, and a sentence only when something went wrong: an
    // ever-present caption under a header button is the second line of a two-line title.
    <div className="flex flex-col items-end gap-1">
      <Button variant="secondary" onClick={() => void download()} disabled={busy}>
        {busy ? 'Готовлю файл…' : 'Скачать SFT JSONL'}
      </Button>
      {failure ? (
        <span role="alert" className="max-w-xs text-right text-caption leading-4 text-rust">
          {failure}
        </span>
      ) : null}
    </div>
  )
}
