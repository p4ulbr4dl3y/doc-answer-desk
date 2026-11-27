import type { Page } from '@playwright/test'

/** A deployment without a second answerer, for flows that don't test pipeline settings. */
export async function routeInfo(page: Page): Promise<void> {
  await page.route('**/v1/info', (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    return route.fulfill({
      json: {
        namespace: 'default',
        corpus: 'default',
        corpus_version: '1',
        index_hash: 'hash',
        pipeline_hash: 'hash',
        stages: [],
      },
    })
  })
}
