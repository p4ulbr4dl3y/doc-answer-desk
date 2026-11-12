import type { Locator, Page } from '@playwright/test'

import { routeApi, routeNeedsToken } from './fixtures/api'
import { DOCUMENT_ID } from './fixtures/corpus'
import { expect, test } from './test'

/** A sign saves space only if the finger still has a target and the reader still has a name. */
async function expectTarget(button: Locator, minimum: number) {
  const box = await button.boundingBox()
  expect(box).not.toBeNull()
  expect(box!.width).toBeGreaterThanOrEqual(minimum)
  expect(box!.height).toBeGreaterThanOrEqual(minimum)
  const signs = button.locator('svg')
  expect(await signs.count()).toBeGreaterThan(0)
  for (const sign of await signs.all()) {
    await expect(sign).toHaveAttribute('aria-hidden', 'true')
  }
}

/** Hold a real fetch stream open without a clock; abort closes it, as the server would. */
async function holdAnswer(page: Page) {
  await page.addInitScript(() => {
    const original = window.fetch.bind(window)
    window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      if (!url.includes('/ask/stream')) return original(input, init)
      const counter = window as Window & { __askCalls?: number }
      counter.__askCalls = (counter.__askCalls ?? 0) + 1
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          init?.signal?.addEventListener('abort', () => {
            controller.error(new DOMException('Aborted', 'AbortError'))
          })
        },
      })
      return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
    }
  })
}

for (const width of [320, 390, 1440]) {
  test(`composer signs keep their names and geometry at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await routeApi(page)
    await holdAnswer(page)
    // An existing dialogue keeps the composer in place. A new question from the welcome
    // screen navigates to its session, where the composer intentionally moves to the foot.
    await page.goto('/chat/s-arenda')

    const form = page.locator('form').filter({ has: page.getByRole('textbox', { name: 'Вопрос' }) })
    const send = page.getByRole('button', { name: 'Спросить', exact: true })
    const attach = page.getByRole('button', { name: 'Прикрепить', exact: true })
    const thinking = page.getByRole('button', { name: /^Мышление:/ })
    await expect(send).toBeVisible()
    await expect(attach).toHaveAttribute('title', 'Прикрепить документ')
    const minimum = width < 768 ? 44 : 32
    await expectTarget(send, minimum)
    await expectTarget(attach, minimum)
    await expectTarget(thinking, minimum)

    // The value changes, but its reserved box does not move the send action beside it.
    const sendBox = await send.boundingBox()
    const thinkingBox = await thinking.boundingBox()
    await thinking.click()
    await page.getByRole('menuitemradio', { name: /выключено/ }).click()
    await expect(page.getByRole('button', { name: 'Мышление: выкл' })).toBeVisible()
    expect(await thinking.boundingBox()).toEqual(thinkingBox)
    expect(await send.boundingBox()).toEqual(sendBox)

    await page.getByRole('textbox', { name: 'Вопрос' }).fill('Проверка остановки')
    const formBox = await form.boundingBox()
    const sendNode = await send.elementHandle()
    await send.click()

    const stop = page.getByRole('button', { name: 'Стоп', exact: true })
    await expect(stop).toBeVisible()
    await expect(stop).toHaveAttribute('title', 'Остановить ответ')
    await expectTarget(stop, minimum)
    const stopBox = await stop.boundingBox()
    expect(stopBox!.width).toBe(sendBox!.width)
    expect(stopBox!.height).toBe(sendBox!.height)
    expect(stopBox!.x).toBe(sendBox!.x)
    expect(Math.abs(stopBox!.y - sendBox!.y)).toBeLessThanOrEqual(0.5)
    const pendingFormBox = await form.boundingBox()
    // Chromium rounds a disabled textarea's intrinsic two-row box by a quarter pixel.
    // The action row and the form's place/width are exact; the reading field keeps its rows.
    expect(pendingFormBox!.x).toBe(formBox!.x)
    expect(pendingFormBox!.width).toBe(formBox!.width)
    expect(Math.abs(pendingFormBox!.height - formBox!.height)).toBeLessThanOrEqual(0.5)
    expect(Math.abs(pendingFormBox!.y - formBox!.y)).toBeLessThanOrEqual(0.5)
    // The hidden submit is still the same DOM node, not a replacement under the click.
    expect(await sendNode!.evaluate((node) => node.isConnected)).toBe(true)
    await expect(send).toBeHidden()

    await stop.click()
    await expect(send).toBeVisible()
    await expect(page.getByRole('textbox', { name: 'Вопрос' })).toHaveValue('Проверка остановки')
    // Count the fetch itself: an aborted request may never reach Playwright's network event.
    expect(await page.evaluate(() => (window as Window & { __askCalls?: number }).__askCalls)).toBe(
      1,
    )
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  })
}

test('the key reveal is a named touch target and returns focus to the field', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  await routeNeedsToken(page)
  await page.goto('/')
  const field = page
    .getByRole('textbox', { name: 'Ключ доступа' })
    .or(page.locator('input[aria-label="Ключ доступа"]'))
  await field.fill('test-key-not-a-real-secret')

  const show = page.getByRole('button', { name: 'Показать', exact: true })
  await expectTarget(show, 44)
  await expect(show).toHaveAttribute('title', 'Показать ключ доступа')
  await show.click()
  await expect(field).toHaveAttribute('type', 'text')
  await expect(field).toBeFocused()
  const hide = page.getByRole('button', { name: 'Скрыть', exact: true })
  await expect(hide).toHaveAttribute('aria-pressed', 'true')
  await hide.click()
  await expect(field).toHaveAttribute('type', 'password')
  await expect(field).toBeFocused()
})

test('document search and page edit keep their names on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await routeApi(page)
  await page.goto(`/corpus/${DOCUMENT_ID}`)

  const search = page.getByRole('button', { name: 'Найти в тексте документа', exact: true })
  await expectTarget(search, 44)
  await search.click()
  await expect(page.getByRole('search', { name: 'Поиск по документу' })).toBeVisible()
  await page.getByRole('button', { name: 'Закрыть поиск' }).click()

  const edit = page.getByRole('button', { name: 'Правка страницы 1', exact: true })
  await expectTarget(edit, 44)
  await expect(edit).toHaveAttribute('title', 'Правка страницы 1')
  await edit.click()
  await expect(page.getByRole('textbox', { name: 'Текст блока 1' })).toBeVisible()
})
