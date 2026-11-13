import { expect, test } from './test'
import type { Page } from '@playwright/test'

import { routeApi } from './fixtures/api'

/**
 * The picker must not fall on the section under the composer.
 *
 * Below `lg` the dialogue and the rail of recent dialogues stand in one column, so a
 * floating picker opened under the composer landed on the rail and cut its words in half
 * («НЕДАВНИЕ Д…», «ЧТО ДОЛЖЕН ДЕ…»). From `lg` the rail stands beside the composer, and
 * the picker floats over the empty paper under it (ADR-0111).
 */

/**
 * The box the reader sees: the picker itself, or the panel that carries it when it
 * floats — the padding and the border around the list are part of what covers the page.
 */
type Box = { top: number; bottom: number; left: number; right: number }

async function pickerBox(page: Page): Promise<Box | null> {
  return page.evaluate(() => {
    const dialog = document.querySelector('[role="dialog"][aria-label="Прикрепить документ"]')
    if (!dialog) return null
    let node: Element = dialog
    for (let parent = dialog.parentElement; parent; parent = parent.parentElement) {
      const position = getComputedStyle(parent).position
      if (position === 'absolute' || position === 'fixed') {
        node = parent
        break
      }
    }
    const rect = node.getBoundingClientRect()
    return { top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right }
  })
}

/** The area two boxes share, in square pixels. Zero means they do not touch. */
function shared(a: Box, b: Box) {
  const width = Math.min(a.right, b.right) - Math.max(a.left, b.left)
  const height = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)
  return width > 0 && height > 0 ? width * height : 0
}

test('the document picker does not cover the recent dialogues on a 768px screen', async ({
  page,
}) => {
  await page.setViewportSize({ width: 768, height: 900 })
  await routeApi(page)
  await page.goto('/')

  await page.getByRole('button', { name: 'Прикрепить', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Прикрепить документ' })).toBeVisible()

  const picker = await pickerBox(page)
  const heading = await page.getByRole('heading', { name: 'Недавние диалоги' }).boundingBox()
  expect(picker).not.toBeNull()
  expect(heading).not.toBeNull()
  const rail: Box = {
    top: heading!.y,
    bottom: heading!.y + heading!.height,
    left: heading!.x,
    right: heading!.x + heading!.width,
  }
  expect(shared(picker!, rail)).toBe(0)
})

test('the document picker floats over the paper on a 1024px screen', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 900 })
  await routeApi(page)
  await page.goto('/')

  // The composer is the form the attach button lives in. A floating picker leaves the
  // card the size it was; an opening one grows it and moves the page.
  const card = page
    .locator('form')
    .filter({ has: page.getByRole('button', { name: 'Прикрепить' }) })
  const before = await card.boundingBox()

  await page.getByRole('button', { name: 'Прикрепить', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Прикрепить документ' })).toBeVisible()

  const after = await card.boundingBox()
  expect(after?.height).toBe(before?.height)
})
