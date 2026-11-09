import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

import { routeAnswer } from './sse'

/** A question narrowed to two documents keeps the filter in `/ask`, not in the answer. */
const ME = { kind: 'local', scopes: ['*'] }
const DOCUMENTS = {
  namespace: 'default',
  documents: [
    {
      document_id: 'doc-1',
      display_name: 'Договор аренды',
      title: 'Договор аренды',
      source_name: 'dogovor.pdf',
      page_from: 0,
      page_to: 4,
      chunks: 7,
      origin: 'upload',
      title_source: 'ocr',
    },
    {
      document_id: 'doc-2',
      display_name: 'Акт приёма',
      title: 'Акт приёма',
      source_name: 'akt.pdf',
      page_from: 0,
      page_to: 1,
      chunks: 2,
      origin: 'upload',
      title_source: 'ocr',
    },
  ],
  total: 2,
  next_after: null,
}
const SESSIONS = { sessions: [] }
const JOBS = { jobs: [] }
const SESSION_DETAIL = {
  session: {
    session_id: 'session-1',
    namespace: 'default',
    title: 'Оплата',
    model: 'fake',
    pipeline_hash: 'hash',
    started_at: '2026-11-01T08:00:00Z',
  },
  messages: [
    {
      seq: 1,
      role: 'user',
      text: 'сроки оплаты',
      ts: '2026-11-01T08:00:00Z',
      citations: [],
    },
    {
      seq: 2,
      role: 'assistant',
      text: 'Оплата - 30 календарных дней.',
      ts: '2026-11-01T08:00:01Z',
      citations: [],
    },
  ],
  next_before: null,
}

async function fixtures(page: Page) {
  await page.route('**/me', (route) => route.fulfill({ json: ME }))
  await page.route('**/documents**', (route) => route.fulfill({ json: DOCUMENTS }))
  await page.route('**/sessions**', (route) => route.fulfill({ json: SESSIONS }))
  await page.route('**/jobs**', (route) => route.fulfill({ json: JOBS }))
  await page.route('**/sessions/*', (route) => route.fulfill({ json: SESSION_DETAIL }))
}

test('a question is sent only for the chosen documents', async ({ page }) => {
  let asked: unknown
  await fixtures(page)
  await routeAnswer(page, { text: 'Оплата - 30 дней.' }, (body) => {
    asked = body
  })

  await page.goto('/?docs=doc-1,doc-2&k=10')

  // No sentence under the field: the chips already name the two documents, and the mode
  // that keeps the question inside them is the checked line in the settings.
  await expect(page.getByText('Договор аренды')).toBeVisible()
  await expect(page.getByText('Акт приёма')).toBeVisible()
  await page.getByRole('button', { name: 'Настройки' }).click()
  await expect(page.getByRole('checkbox', { name: 'Только по выбранным документам' })).toBeChecked()
  await page.keyboard.press('Escape')

  await page.getByRole('textbox', { name: 'Вопрос' }).fill('сроки оплаты')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()

  await expect(page).toHaveURL(/\/chat\//)
  expect(asked).toMatchObject({ query: 'сроки оплаты', document_ids: ['doc-1', 'doc-2'], k: 10 })
})

test('turning the strict filter off asks over the whole corpus', async ({ page }) => {
  let asked: unknown
  await fixtures(page)
  await routeAnswer(page, { text: 'Оплата - 30 дней.' }, (body) => {
    asked = body
  })

  await page.goto('/?docs=doc-1,doc-2')

  await page.getByText('Настройки', { exact: true }).click()
  await page.getByRole('checkbox', { name: 'Только по выбранным документам' }).uncheck()
  await expect(
    page.getByText('Выбрано: 2 документа, но вопрос идёт по всем документам.'),
  ).toBeVisible()

  await page.getByRole('textbox', { name: 'Вопрос' }).fill('сроки оплаты')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()

  await expect(page).toHaveURL(/\/chat\//)
  expect(asked).toMatchObject({ query: 'сроки оплаты', document_ids: [] })
})
