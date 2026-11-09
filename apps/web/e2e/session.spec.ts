import { expect, test } from '@playwright/test'

const SECRET = 'ocrrag_test_key'
const ME = { kind: 'token', scopes: ['ask'] }

/** Browser bearer stays in memory; reload gets it back only through the HttpOnly cookie. */
test('login stores no bearer and reload restores through the refresh cookie', async ({ page }) => {
  const refreshRequests: Array<{ authorization: string | undefined; cookie: string | undefined }> =
    []
  await page.route('**/v1/auth/csrf', (route) =>
    route.fulfill({
      json: { csrf_token: 'csrf-test' },
      headers: { 'Set-Cookie': 'ocrrag.csrf=csrf-test; Path=/; SameSite=Lax' },
    }),
  )
  await page.route('**/v1/auth/refresh', async (route) => {
    const request = route.request()
    refreshRequests.push({
      authorization: request.headers().authorization,
      cookie: request.headers().cookie,
    })
    expect(request.headers()['x-ocrrag-csrf']).toBe('csrf-test')
    const initial = request.headers().authorization === `Bearer ${SECRET}`
    if (!initial && !request.headers().cookie?.includes('ocrrag.refresh=')) {
      return route.fulfill({
        status: 401,
        json: { error: { code: 'Unauthenticated', message: 'no session' } },
      })
    }
    return route.fulfill({
      json: { access_token: SECRET },
      headers: {
        'Set-Cookie': 'ocrrag.refresh=opaque-session; Path=/v1/auth; HttpOnly; SameSite=Lax',
      },
    })
  })
  await page.route('**/v1/me', (route) => {
    const authorization = route.request().headers().authorization
    return authorization === `Bearer ${SECRET}`
      ? route.fulfill({ json: ME })
      : route.fulfill({
          status: 401,
          json: { error: { code: 'Unauthenticated', message: 'key required' } },
        })
  })

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Ключ доступа' })).toBeVisible()
  await page.getByLabel('Ключ доступа').fill(SECRET)
  await page.getByRole('button', { name: 'Продолжить' }).click()
  await expect(page.getByRole('textbox')).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('ocrrag.token'))).toBeNull()

  await expect
    .poll(async () => {
      const cookies = await page.context().cookies()
      return cookies.some((c) => c.name === 'ocrrag.refresh')
    })
    .toBe(true)

  await page.reload()
  await expect(page.getByRole('textbox')).toBeVisible()
  expect(
    refreshRequests.some(
      (request) => !request.authorization && request.cookie?.includes('ocrrag.refresh='),
    ),
  ).toBe(true)
  expect(await page.evaluate(() => localStorage.getItem('ocrrag.token'))).toBeNull()
})
