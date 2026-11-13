import { expect, test } from './test'

import { routeInfo } from './fixtures/info'

test('a user explicitly submits feedback for one saved answer', async ({ page }) => {
  const started = '2026-11-01T08:00:00+00:00'
  await routeInfo(page)
  await page.route('**/v1/me', (route) => route.fulfill({ json: { kind: 'local', scopes: ['*'] } }))
  await page.route('**/v1/documents**', (route) =>
    route.fulfill({ json: { namespace: 'default', documents: [], total: 0, next_after: null } }),
  )
  await page.route('**/v1/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/v1/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/v1/feedback/availability', (route) =>
    route.fulfill({ json: { available: true } }),
  )
  await page.route('**/v1/sessions/s1**', (route) =>
    route.fulfill({
      json: {
        session: {
          session_id: 's1',
          title: 'Вопрос',
          namespace: 'default',
          pipeline_hash: 'hash',
          model: '',
          started_at: started,
        },
        messages: [
          {
            seq: 1,
            role: 'user',
            text: 'Вопрос',
            ts: started,
            citations: [],
            body: [],
            steps: [],
            grounding: 'answerer',
            truncated: false,
          },
          {
            seq: 2,
            question_seq: 1,
            role: 'assistant',
            text: 'Ответ',
            ts: started,
            citations: [],
            body: [],
            steps: [],
            grounding: 'answerer',
            truncated: false,
          },
        ],
        next_before: null,
        questions_before: 0,
      },
    }),
  )
  let body: unknown = null
  await page.route('**/v1/feedback/s1/2', async (route) => {
    body = route.request().postDataJSON()
    return route.fulfill({ json: { id: 1 } })
  })
  await page.goto('/chat/s1')
  const helpful = page.getByRole('button', { name: 'Полезно' })
  await helpful.click()
  await expect(helpful).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: 'Есть проблема' })).toHaveAttribute(
    'aria-pressed',
    'false',
  )
  await expect(page.getByText(/проверяющий получит этот вопрос/)).toBeVisible()
  expect(body).toBeNull()
  await page.getByRole('button', { name: 'Отправить отзыв' }).click()
  await expect(page.getByText('Отзыв отправлен')).toBeVisible()
  expect(body).toMatchObject({ consent: true, rating: 'helpful', session_started_at: started })
})

test('feedback works on the first streamed answer of a new session', async ({ page }) => {
  const started = '2026-11-01T08:00:00+00:00'
  await routeInfo(page)
  await page.route('**/v1/me', (route) => route.fulfill({ json: { kind: 'local', scopes: ['*'] } }))
  await page.route('**/v1/documents**', (route) =>
    route.fulfill({ json: { namespace: 'default', documents: [], total: 0, next_after: null } }),
  )
  await page.route('**/v1/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/v1/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/v1/feedback/availability', (route) =>
    route.fulfill({ json: { available: true } }),
  )
  await page.route('**/v1/sessions/*', (route) =>
    route.fulfill({
      json: {
        session: {
          session_id: new URL(route.request().url()).pathname.split('/').pop(),
          title: 'Первый вопрос',
          namespace: 'default',
          pipeline_hash: 'hash',
          model: '',
          started_at: started,
        },
        messages: [],
        next_before: null,
        questions_before: 0,
      },
    }),
  )
  let feedbackPath = ''
  let feedbackBody: unknown = null
  await page.route('**/v1/feedback/*/*', (route) => {
    feedbackPath = new URL(route.request().url()).pathname
    feedbackBody = route.request().postDataJSON()
    return route.fulfill({ json: { id: 1 } })
  })
  await page.route('**/v1/ask/stream', (route) => {
    const data = route.request().postDataJSON() as { session: string }
    return route.fulfill({
      contentType: 'text/event-stream',
      body: `event: answer\ndata: ${JSON.stringify({ namespace: 'default', session: data.session, question_seq: 1, message_seq: 2, answer: { text: 'Первый ответ', citations: [], grounding: 'answerer', attrs: {} } })}\n\n`,
    })
  })
  await page.goto('/')
  await page.getByRole('textbox', { name: 'Вопрос' }).fill('Первый вопрос')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()
  await expect(page).toHaveURL(/\/chat\//)
  const sessionId = new URL(page.url()).pathname.split('/').pop()
  await expect(page.getByText('Первый ответ')).toBeVisible()
  await page.getByRole('button', { name: 'Полезно' }).click()
  await page.getByRole('button', { name: 'Отправить отзыв' }).click()
  await expect(page.getByText('Отзыв отправлен')).toBeVisible()
  expect(feedbackPath).toBe(`/v1/feedback/${sessionId}/2`)
  expect(feedbackBody).toMatchObject({
    consent: true,
    rating: 'helpful',
    session_started_at: started,
  })
})
