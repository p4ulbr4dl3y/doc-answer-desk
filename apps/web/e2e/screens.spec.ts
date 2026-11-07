import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

import { routeApi } from './fixtures/api'
import { applyTheme, freezeClock, pinFrame, pinLocale, settleFonts } from './fixtures/scene'
import { SCENES, heightOf } from './screens/catalogue'
import type { Scene } from './screens/catalogue'

/**
 * The picture stand.
 *
 * One test, one screen, one file: `screens/<theme>/<width>/<name>.png`, so a reviewer opens
 * the folder and sees the product rather than running it. The name comes from the catalogue
 * (`scenes.json`), which means a moved element is a changed file and a renamed screen is a
 * renamed file — never a picture quietly matching another one.
 *
 * PNG is the format on disk, not a preference: Playwright's own comparator reads PNG only.
 * The directory is therefore ignored by Git — these are artefacts of a run, published by
 * CI. `make ui-screens` collects them and draws one lossless WebP contact sheet.
 */

for (const scene of SCENES) {
  test(`screen: ${scene.name}`, async ({ page }) => {
    // A picture of a broken screen is worse than no picture: it looks deliberate. Anything
    // the page reports as an error, and any request the fixtures did not answer, fails the
    // scene before the shutter opens.
    const problems: string[] = []
    page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`))
    page.on('console', (message) => {
      // A scene that pictures a refusal is *expected* to log the refusal: the browser says
      // so on every non-2xx response. Any other console error is a broken screen.
      if (message.type() !== 'error') return
      const expected =
        scene.fail !== undefined && message.text().includes('Failed to load resource')
      if (!expected) problems.push(`console: ${message.text()}`)
    })
    page.on('requestfailed', (request) => {
      const failure = request.failure()?.errorText ?? ''
      // A cancelled request is the app aborting its own stream, not a missing answer.
      if (!failure.includes('ERR_ABORTED')) {
        problems.push(`request failed: ${request.method()} ${request.url()} (${failure})`)
      }
    })

    await stageScene(page, scene)
    await page.goto(scene.route, { waitUntil: 'networkidle' })
    await settle(page, scene)

    // The whole-app catch-all is never a scene: it means the bundle itself fell over, and a
    // screenshot of it would read as a deliberate empty state.
    await expect(page.locator('body'), problems.join('\n')).not.toContainText('Что-то пошло не так')
    // A scene is not allowed to be a blank page: every screen in the catalogue has either a
    // heading or a control, and a frame with neither is a failure that would otherwise look
    // like a very quiet design.
    await expect(page.getByRole('heading').first()).toBeVisible()
    await expect(page).toHaveScreenshot(`${scene.name}.png`, {
      // The page, not an element: a screen that runs past the fold is exactly the case that
      // hides a broken composer, so the picture is the document, not the window.
      fullPage: true,
      animations: 'disabled',
      caret: 'hide',
      scale: 'css',
      // A diff here is a finding, not a tolerance to tune. Anything that needs a mask
      // belongs in the scene, not in a threshold: a mask hides the regression too.
      maxDiffPixels: 0,
    })
    expect(problems, problems.join('\n')).toEqual([])
  })
}

/**
 * Put the browser in the room the scene describes.
 *
 * Order matters: the clock, the locale and the theme all have to be in place before the
 * first script runs, because `index.html` resolves the theme in a blocking script and the
 * bundle reads the clock as it mounts.
 */
async function stageScene(page: Page, scene: Scene): Promise<void> {
  await freezeClock(page)
  await pinLocale(page)
  await pinFrame(page, { width: scene.viewport, height: heightOf(scene.viewport) })
  await applyTheme(page, { theme: scene.theme ?? 'light' })
  await routeApi(page, {
    ...(scene.fail ? { fail: scene.fail } : {}),
    ...(scene.pending ? { pending: true } : {}),
  })
}

/**
 * Wait for the screen to stop moving.
 *
 * `networkidle` says the requests are done; it does not say the fonts have swapped (the
 * heading is a different width in the fallback face) or that the browser has repainted with
 * them. Both are awaited here, and then the palette — the one screen with no route of its
 * own — is opened the way a reader opens it.
 */
async function settle(page: Page, scene: Scene): Promise<void> {
  await settleFonts(page)
  // A refused request is this screen's answer, not a state it passes through: the client
  // retries once, so a shutter opened at `networkidle` photographed a skeleton and called
  // it an error screen. The scene waits for the refusal to be printed.
  if (scene.fail) {
    await expect(page.getByRole('alert').first()).toBeVisible()
  }
  if (scene.open === 'palette') {
    // The event is the app's own door (ADR-0039): the shortcut dispatches it, so a picture
    // opened this way is the picture a person gets.
    await page.evaluate(() => window.dispatchEvent(new Event('ocrrag:palette')))
    await expect(page.getByRole('dialog')).toBeVisible()
  }
  // Text that wraps differently does not just move one glyph: it reflows the page, so the
  // frame is taken after the swap has been painted rather than one tick after the fetch.
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  )
}
