import { expect, test } from './test'

test('the preview server refuses API traffic that bypasses browser routes', async ({ request }) => {
  // APIRequestContext does not pass through page/context.route: this exercises the server's
  // own guard, including in the window where the browser page is being torn down.
  const response = await request.get('/v1/info')
  expect(response.status()).toBe(503)
  expect(await response.json()).toMatchObject({ error: { code: 'UnmockedRequest' } })
})
