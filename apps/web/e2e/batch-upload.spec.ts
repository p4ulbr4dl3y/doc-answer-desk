import { expect, test } from './test'

import { routeInfo } from './fixtures/info'

/** Two scans in one gesture: one upload request and one visible job. */
const ME = { kind: 'local', scopes: ['*'] }
const EMPTY_DOCUMENTS = { namespace: 'default', documents: [], total: 0, next_after: null }
const SESSIONS = { sessions: [] }
const SOURCES = { namespace: 'default', sources: [], connector: '', location: '' }
const JOBS = {
  jobs: [
    {
      job_id: 'job-1',
      state: 'queued',
      processed: 0,
      total: 2,
      created_at: '2026-11-01T08:00:00Z',
      started_at: null,
      finished_at: null,
      kind: 'upload',
      targets: [],
      documents: [],
    },
    {
      job_id: 'job-2',
      state: 'queued',
      processed: 0,
      total: 1,
      created_at: '2026-11-01T08:00:01Z',
      started_at: null,
      finished_at: null,
      kind: 'upload',
      targets: [],
      documents: [],
    },
  ],
}

test.beforeEach(async ({ page }) => {
  await routeInfo(page)
})

test('two files become one upload and one visible job', async ({ page }) => {
  let uploads = 0
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: EMPTY_DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/sources**', (route) => route.fulfill({ json: SOURCES }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/jobs/*', (route) =>
    route.fulfill({
      json: {
        job_id: 'job-1',
        state: 'running',
        stage: 'ocr',
        processed: 1,
        total: 2,
        created_at: '2026-11-01T08:00:00Z',
        started_at: '2026-11-01T08:00:01Z',
        finished_at: null,
        kind: 'upload',
        targets: [],
        documents: [],
        reports: [],
      },
    }),
  )
  await page.route('**/documents/uploads', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    uploads += 1
    await route.fulfill({
      json: { job_id: `job-${uploads}`, state: 'queued' },
      status: 202,
    })
  })

  await page.goto('/queue')

  await page.setInputFiles('input[type=file]', [
    { name: 'scan-one.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1') },
    { name: 'scan-two.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-2') },
  ])

  // The drafts are one card under the header, one row per file (`DraftList`), not a
  // standalone list with a label of its own: «Файлы к загрузке» names the section.
  const drafts = page.getByRole('region', { name: 'Файлы к загрузке' })
  await expect(drafts).toBeVisible()
  await expect(drafts.getByRole('listitem')).toHaveCount(2)
  await page.getByRole('textbox', { name: 'Название для scan-one.pdf' }).fill('Первый скан')
  await page.getByRole('textbox', { name: 'Название для scan-two.pdf' }).fill('Второй скан')

  await page.getByRole('button', { name: 'Загрузить 2 файла' }).click()

  await expect(page).toHaveURL(/job-1/)
  expect(uploads).toBe(1)
})

test('a running job is visible from every screen', async ({ page }) => {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: EMPTY_DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) =>
    route.fulfill({
      json: {
        jobs: [
          {
            job_id: 'job-1',
            state: 'running',
            processed: 3,
            total: 10,
            created_at: '2026-11-01T08:00:00Z',
            started_at: '2026-11-01T08:00:01Z',
            finished_at: null,
            kind: 'upload',
            targets: [],
            documents: [],
          },
        ],
      },
    }),
  )

  await page.goto('/')

  // The header is hidden on a phone and the queue tab owns the count on a desk: wherever
  // the reader goes, one link says that work is happening and how far it has come.
  await expect(page.getByRole('link', { name: /идёт обработка, 3 из 10/ })).toBeVisible()

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByRole('link', { name: /Идёт обработка\s*3 из 10/ })).toBeVisible()
})
