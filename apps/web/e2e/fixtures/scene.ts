import type { Page } from '@playwright/test'

/**
 * The room a screenshot is taken in.
 *
 * A picture of a screen is only evidence if the screen was the same screen twice. That is
 * not free: `formatWhen` prints "сегодня" against the real clock, fonts arrive over the
 * network, and an element can still be mid-transition when the shutter opens. Everything
 * that could differ between two runs of the same commit is pinned here, in one place, so a
 * diff in a picture means the interface changed rather than the weather.
 */

/**
 * The moment every fixture sits at: Thursday, 6 November 2026, 12:40 Moscow time.
 *
 * It is not arbitrary. It is a weekday in the middle of the day, so a queue row, a session
 * row and a document row all date to "сегодня" and the list is drawn without a scroll. It
 * is November, so a "5 ноября" is yesterday rather than a stale month, and 2026 is the year
 * every fixture's `started_at` uses — `formatDay` drops the year only when it matches.
 */
export const FROZEN_TIME = new Date('2026-11-06T09:40:00.000Z')

/**
 * Pin the page's clock before the first script runs.
 *
 * `clock.setFixedTime` beats `Date.now` at its source, so the app's own bootstrap script
 * in `index.html` — which runs before the bundle — sees the frozen instant too. A stub
 * installed by `addInitScript` afterwards would leave that first read on the real clock and
 * the screen could paint one frame of another day.
 */
export async function freezeClock(page: Page): Promise<void> {
  await page.clock.setFixedTime(FROZEN_TIME)
}

/**
 * Pin the locale and the time zone.
 *
 * The product speaks Russian and formats dates in `ru-RU`; an image rendered under
 * `en-US` would be a picture of a different product. The time zone matters twice over: the
 * clock in a row and the day boundary that decides whether that row says "сегодня".
 */
export async function pinLocale(page: Page): Promise<void> {
  await page.addInitScript(() => {
    // Runs before the bundle: a redefined `Intl` is what the app's formatters capture.
    const ru = ['ru-RU', 'ru']
    const original = Intl.DateTimeFormat
    Intl.DateTimeFormat = function (
      locales?: string | string[],
      options?: Intl.DateTimeFormatOptions,
    ) {
      // Anything the app leaves unspecified is Russian here; an explicit locale wins.
      return new original(locales ?? ru, options)
    } as typeof Intl.DateTimeFormat
    Object.assign(Intl.DateTimeFormat, original)
    // `construct` only: the static members (`supportedLocalesOf`) are looked up through the
    // proxy's target, so they keep working without being copied by hand.
    Intl.NumberFormat = new Proxy(Intl.NumberFormat, {
      construct(target, args: [string | string[] | undefined, Intl.NumberFormatOptions?]) {
        return new target(args[0] ?? ru, args[1])
      },
    })
    Object.defineProperty(Intl, 'RelativeTimeFormat', {
      configurable: true,
      writable: true,
      value: new Proxy(Intl.RelativeTimeFormat, {
        construct(target, args: [string | string[] | undefined, Intl.RelativeTimeFormatOptions?]) {
          return new target(args[0] ?? ru, args[1])
        },
      }),
    })
  })
}

/**
 * Wait until the fonts the page actually uses are in.
 *
 * The typefaces are self-hosted and subset by `unicode-range`, so a screenshot taken on the
 * first frame can catch a fallback face mid-swap — and the serif heading is a different
 * width in Georgia than in Source Serif. `document.fonts.ready` alone is not enough: it
 * resolves when the *requested* faces settle, and a face is requested when a node needs it.
 * Asking for the families by name first makes that request happen before the wait.
 */
export async function settleFonts(page: Page): Promise<void> {
  await page.evaluate(async () => {
    const samples = [
      '400 16px "Source Serif 4 Variable"',
      '400 16px "IBM Plex Sans Variable"',
      '400 16px "IBM Plex Mono"',
    ]
    await Promise.all(samples.map((font) => document.fonts.load(font, 'Аа Aa 0')))
    await document.fonts.ready
  })
}

/**
 * Whether the room is lit, and whether a scan is lamplit, before the app reads either.
 *
 * `index.html` resolves the theme from `localStorage` first and from the operating system
 * second, so both are written here: the stored choice is what a returning reader would
 * have, and the media preference is the fallback for the fixtures that ask for "system".
 */
export async function applyTheme(
  page: Page,
  options: { theme: 'light' | 'dark' | 'system'; scanTone?: 'paper' | 'lamp' },
): Promise<void> {
  const tone = options.scanTone ?? (options.theme === 'dark' ? 'lamp' : 'paper')
  await page.addInitScript(
    ([theme, tone]) => {
      try {
        localStorage.setItem('ocrrag.theme', theme)
        localStorage.setItem('ocrrag.scan', tone)
      } catch {
        // A storage that refuses writes is not a reason to skip the picture: the media
        // preference below still decides, and `?theme=` in the URL is not part of the app.
      }
    },
    [options.theme, tone] as const,
  )
  await page.emulateMedia({ colorScheme: options.theme === 'dark' ? 'dark' : 'light' })
}

/**
 * The frame the app draws in.
 *
 * Motion is off for two reasons: a transition caught halfway is a picture of an animation
 * rather than of a screen, and the terminal caret in the composer blinks on a timer that no
 * clock stub reaches. `deviceScaleFactor` stays 1 unless a caller asks for a retina pass —
 * two pixel densities in one baseline directory would be two unrelated images with one name.
 */
export async function pinFrame(
  page: Page,
  options: { width: number; height: number; scale?: number },
): Promise<void> {
  await page.setViewportSize({ width: options.width, height: options.height })
  await page.emulateMedia({ reducedMotion: 'reduce' })
}

/** Everything above, in the order the page needs it: state first, then the shutter. */
export async function stage(
  page: Page,
  options: {
    width: number
    height: number
    theme: 'light' | 'dark' | 'system'
    scanTone?: 'paper' | 'lamp'
  },
): Promise<void> {
  await freezeClock(page)
  await pinLocale(page)
  await pinFrame(page, options)
  await applyTheme(page, options)
}
