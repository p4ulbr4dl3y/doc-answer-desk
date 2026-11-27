import { expect, test as base } from '@playwright/test'
import type { Page } from '@playwright/test'

/**
 * Functional browser tests own every API response. A missing page.route must never fall
 * through Vite's proxy to a real service; report it even when the UI tolerates the error.
 * Page-specific routes take precedence over this context-level safety net.
 */
export const test = base.extend<{ isolatedApi: void }>({
  isolatedApi: [
    async ({ context, page }, use) => {
      const unexpected: string[] = []
      await context.route(/\/v1(?:\/|\?|$)/, async (route) => {
        const request = route.request()
        unexpected.push(`${request.method()} ${new URL(request.url()).pathname}`)
        await route.fulfill({
          status: 503,
          json: { error: { code: 'UnmockedRequest', message: 'Unmocked API request' } },
        })
      })
      // Existing flows do not exercise feedback; page-specific routes may enable it.
      await page.route('**/v1/feedback/availability', (route) =>
        route.fulfill({ json: { available: false } }),
      )
      await use()
      // Keep the page and routes alive through teardown, then stop it before asserting.
      // The preview server also blocks late requests that race page/route shutdown.
      await page.close()
      expect(unexpected, 'Every API request needs an explicit fixture').toEqual([])
    },
    { auto: true },
  ],
})

/**
 * How far the page scrolls sideways, in CSS pixels: 0 means nothing pushed it wider.
 *
 * `scrollWidth === viewport width` held only where scrollbars overlay the page (macOS): a
 * Linux or Windows Chromium gives the vertical scrollbar its own 15px, the layout box is
 * 305px wide at a 320px viewport, and a page with no overflow at all failed the check.
 * `clientWidth` is the box the content actually has.
 */
export async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() =>
    Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth),
  )
}

export { expect }
