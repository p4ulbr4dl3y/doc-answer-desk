import { expect, test } from '@playwright/test'
import type { Locator, Page } from '@playwright/test'

/**
 * The live turn, proved without a backend.
 *
 * `route.fulfill` hands the whole body over at once, which would hide the difference
 * between "steps arrive first" and "everything appears after the turn". Patching `fetch`
 * lets the fixture hold the answer back, and lets an abort really end the stream.
 */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      title: 'Акт приёма',
      source_name: 'akt.pdf',
      page_from: 0,
      page_to: 1,
      chunks: 2,
      origin: 'upload',
      title_source: 'ocr',
    },
  ],
  total: 1,
  next_after: null,
}
const SESSIONS = { sessions: [] }
const JOBS = { jobs: [] }
const SESSION_DETAIL = {
  session: {
    session_id: 'session-1',
    namespace: 'default',
    title: 'Акт',
    model: 'fake',
    pipeline_hash: 'hash',
    started_at: '2026-11-01T08:00:00Z',
  },
  messages: [
    {
      seq: 1,
      role: 'user',
      text: 'что это за документ',
      ts: '2026-11-01T08:00:00Z',
      citations: [],
    },
    {
      seq: 2,
      role: 'assistant',
      text: 'Это акт приёма.',
      ts: '2026-11-01T08:00:01Z',
      citations: [],
      steps: [],
    },
  ],
  next_before: null,
}

const CITATION = {
  document_id: 'doc-1',
  chunk_id: 'chunk-1',
  page_from: 0,
  page_to: 1,
  snippet: 'Акт подписан сторонами.',
  source: 'upload:akt.pdf',
  block_ids: [],
}

const STEP = `event: step\r\ndata: ${JSON.stringify({ step: 1, kind: 'retrieve', query: 'акт' })}\r\n\r\n`
const HITS = `event: hits\r\ndata: ${JSON.stringify({
  step: 1,
  kind: 'retrieve',
  query: 'акт',
  duration_ms: 40,
  hits: [CITATION],
})}\r\n\r\n`
const REST = [
  `event: delta\r\ndata: ${JSON.stringify({ text: 'Акт ' })}\r\n\r\n`,
  `event: delta\r\ndata: ${JSON.stringify({ text: 'подписан сторонами.' })}\r\n\r\n`,
  `event: answer\r\ndata: ${JSON.stringify({
    namespace: 'default',
    session: 'session-1',
    answer: {
      text: 'Акт подписан сторонами.',
      citations: [CITATION],
      grounding: 'answerer',
      attrs: {},
      steps: [{ step: 1, kind: 'retrieve', query: 'акт', hits: 1, duration_ms: 40 }],
    },
  })}\r\n\r\n`,
].join('')

async function fixtures(page: Page) {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION_DETAIL }))
}

/**
 * The turn's own words before the answer.
 *
 * The stage list is `aria-hidden` and the running stage is announced once through a single
 * live region, so the check reads that one announcement instead of counting copies of the
 * label: the progress line and the announcement say the same thing by design.
 */
function looking(page: Page): Locator {
  return page.getByRole('status').filter({ hasText: 'Ищу в документах' })
}

/** Hold the answer back for `delayMs`; an abort closes the stream instead of leaking it. */
async function holdTheAnswer(page: Page, delayMs: number) {
  await page.addInitScript(
    ({ step, hits, rest, delay }) => {
      const original = window.fetch.bind(window)
      window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
        const url =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.href
              : (input as Request).url
        if (!url.includes('/ask/stream')) return original(input, init)

        const encoder = new TextEncoder()
        let finished = false
        let timer = 0
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(encoder.encode(step + hits))
            timer = window.setTimeout(() => {
              if (finished) return
              finished = true
              controller.enqueue(encoder.encode(rest))
              controller.close()
            }, delay)
            init?.signal?.addEventListener('abort', () => {
              if (finished) return
              finished = true
              window.clearTimeout(timer)
              controller.error(new DOMException('Aborted', 'AbortError'))
            })
          },
        })
        return new Response(body, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        })
      }
    },
    { step: STEP, hits: HITS, rest: REST, delay: delayMs },
  )
}

test('a turn says it is looking while the answer is written', async ({ page }) => {
  await fixtures(page)
  await holdTheAnswer(page, 1500)
  await page.goto('/chat/session-1')

  await page.getByRole('textbox', { name: 'Вопрос' }).fill('что написано в акте')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()

  await expect(looking(page)).toBeVisible()
  await expect(page.getByText('Акт подписан сторонами.')).toHaveCount(0)

  // The answer and its quoted evidence both carry the sentence; the first is the answer.
  await expect(page.getByText('Акт подписан сторонами.').first()).toBeVisible({ timeout: 5_000 })
  await expect(looking(page)).toHaveCount(0)
})

test('stopping a turn clears the live steps and keeps the question', async ({ page }) => {
  await fixtures(page)
  await holdTheAnswer(page, 1500)
  await page.goto('/chat/session-1')

  await page.getByRole('textbox', { name: 'Вопрос' }).fill('что написано в акте')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()
  await expect(looking(page)).toBeVisible()

  // The button says the act; the sentence it would spell out is its title.
  await page.getByRole('button', { name: 'Стоп' }).click()

  await expect(looking(page)).toHaveCount(0)
  await page.waitForTimeout(2_000)
  await expect(page.getByText('Акт подписан сторонами.')).toHaveCount(0)
  await expect(page.getByText('Вопрос не выполнен')).toHaveCount(0)
  await expect(page.getByRole('textbox', { name: 'Вопрос' })).toHaveValue('что написано в акте')
})

test('a dialogue is renamed in place and deleted after one confirmation', async ({ page }) => {
  let title = 'Акт'
  let patched: unknown
  let deleted = false
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/sessions/*', async (route) => {
    const request = route.request()
    if (request.method() === 'PATCH') {
      patched = request.postDataJSON()
      title = (patched as { title: string }).title
      return route.fulfill({ json: { ...SESSION_DETAIL.session, title } })
    }
    if (request.method() === 'DELETE') {
      deleted = true
      return route.fulfill({ status: 204, body: '' })
    }
    return route.fulfill({
      json: { ...SESSION_DETAIL, session: { ...SESSION_DETAIL.session, title } },
    })
  })

  await page.goto('/chat/session-1')
  await expect(page.getByRole('heading', { name: 'Акт' })).toBeVisible()

  await page.getByRole('button', { name: 'Действия с диалогом' }).click()
  await page.getByRole('menuitem', { name: 'Переименовать' }).click()
  await page.getByRole('textbox', { name: 'Название диалога' }).fill('Договор аренды')
  await page.getByRole('button', { name: 'Сохранить' }).click()

  await expect(page.getByRole('heading', { name: 'Договор аренды' })).toBeVisible()
  expect(patched).toEqual({ title: 'Договор аренды' })

  await page.getByRole('button', { name: 'Действия с диалогом' }).click()
  await page.getByRole('menuitem', { name: 'Удалить' }).click()
  await expect(page.getByText('Удалить диалог без возврата?')).toBeVisible()
  await page.getByRole('button', { name: 'Удалить', exact: true }).click()

  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Что найти в документах?' })).toBeVisible()
  expect(deleted).toBe(true)
})

test('a refused rename is an error, not a silent rename', async ({ page }) => {
  await fixtures(page)
  await page.route('**/sessions/*', (route) =>
    route.request().method() === 'PATCH'
      ? route.fulfill({
          status: 403,
          json: { error: { code: 'Forbidden', message: 'у ключа нет права менять диалоги' } },
        })
      : route.fulfill({ json: SESSION_DETAIL }),
  )

  await page.goto('/chat/session-1')
  await page.getByRole('button', { name: 'Действия с диалогом' }).click()
  await page.getByRole('menuitem', { name: 'Переименовать' }).click()
  await page.getByRole('textbox', { name: 'Название диалога' }).fill('Другое имя')
  await page.getByRole('button', { name: 'Сохранить' }).click()

  await expect(page.getByText('Название не сохранилось')).toBeVisible()
  // The wire text is for the log; the screen says what the reader can do.
  await expect(page.getByText('Ваш доступ не включает это действие.')).toBeVisible()
  await expect(page.getByText('у ключа нет права менять диалоги')).toHaveCount(0)
  // The draft stays open: retyping a rejected name is not the reader's job.
  await expect(page.getByRole('textbox', { name: 'Название диалога' })).toHaveValue('Другое имя')
  await page.getByRole('button', { name: 'Отмена' }).click()
  await expect(page.getByRole('heading', { name: 'Акт' })).toBeVisible()
})
