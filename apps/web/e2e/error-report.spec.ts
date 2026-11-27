import { expect, test } from './test'
import { routeInfo } from './fixtures/info'

test('a failed streaming question can be reported only after disclosure', async ({ page }) => {
  await routeInfo(page)
  await page.route('**/v1/me', (route) => route.fulfill({ json: { kind: 'local', scopes: ['*'] } }))
  await page.route('**/v1/documents**', (route) =>
    route.fulfill({ json: { namespace: 'default', documents: [], total: 0, next_after: null } }),
  )
  await page.route('**/v1/jobs**', (route) => route.fulfill({ json: { jobs: [] } }))
  await page.route('**/v1/sessions**', (route) => route.fulfill({ json: { sessions: [] } }))
  await page.route('**/v1/sessions/*', (route) =>
    route.fulfill({
      json: {
        session: {
          session_id: 's1',
          title: 'Вопрос',
          namespace: 'default',
          pipeline_hash: 'hash',
          model: '',
          started_at: '2026-11-01T08:00:00Z',
        },
        messages: [],
        next_before: null,
        questions_before: 0,
      },
    }),
  )
  await page.route('**/v1/feedback/availability', (route) =>
    route.fulfill({ json: { available: true } }),
  )
  await page.route('**/v1/ask/stream', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      headers: { 'x-request-id': '0123456789abcdef' },
      body: 'event: error\ndata: {"code":"TransientError","message":"secret diagnostic"}\n\n',
    }),
  )
  let report: unknown = null
  await page.route('**/v1/error-reports', (route) => {
    report = route.request().postDataJSON()
    return route.fulfill({ status: 201, json: { id: 1 } })
  })
  await page.goto('/chat/s1')
  await page.getByRole('textbox', { name: 'Вопрос' }).fill('Личный вопрос')
  await page.getByRole('button', { name: 'Спросить', exact: true }).click()
  await expect(page.getByText('Вопрос не выполнен')).toBeVisible()
  await page.getByRole('button', { name: 'Сообщить об ошибке' }).click()
  await expect(page.getByText(/автоматически не передаются/)).toBeVisible()
  expect(report).toBeNull()
  await page.getByLabel('Комментарий (необязательно)').fill('Не получилось')
  await page.getByRole('button', { name: 'Отправить сообщение' }).click()
  await expect(page.getByText('Сообщение отправлено')).toBeVisible()
  expect(report).toEqual({
    category: 'server',
    status: 200,
    request_id: '0123456789abcdef',
    comment: 'Не получилось',
    consent: true,
  })
})
