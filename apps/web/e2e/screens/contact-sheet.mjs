#!/usr/bin/env node
/**
 * One picture of every picture.
 *
 * A folder of thirty PNGs answers "did anything break?" only if someone opens all thirty.
 * This writes a single lossless WebP contact sheet — the screens in catalogue order, each
 * scaled to a thumbnail, with its title and its file name under it — so a reviewer sees
 * every screen at once, and two sheets from two runs can be compared side by side.
 *
 * Lossless is not a preference here. The structure is hairlines and the paper is a dithered
 * dot: a lossy encoder spends its budget smoothing exactly the two things the design is
 * made of, and a picture that has been through it can no longer answer "is the rule visible
 * at night?". Measured on this product, lossless WebP is a quarter of the PNG size and
 * identical pixel for pixel.
 *
 * Usage: node e2e/screens/contact-sheet.mjs [--input screens] [--output screens/contact-sheet.webp]
 */

import { readFile, stat } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import path from 'node:path'
import process from 'node:process'
import sharp from 'sharp'

const HERE = path.dirname(new URL(import.meta.url).pathname)
const ROOT = path.resolve(HERE, '../..')

function argument(name, fallback) {
  const at = process.argv.indexOf(`--${name}`)
  return at === -1 ? fallback : process.argv[at + 1]
}

const input = path.resolve(argument('input', path.join(ROOT, 'screens')))
const output = path.resolve(argument('output', path.join(ROOT, 'screens/contact-sheet.webp')))

/**
 * The catalogue is read as JSON rather than imported.
 *
 * `catalogue.ts` is what the spec imports; this script runs under plain Node, which does
 * not parse TypeScript. The table itself lives in `scenes.json`, which both can read, so
 * there is one catalogue rather than two that drift.
 */
async function readCatalogue() {
  return JSON.parse(await readFile(path.join(ROOT, 'e2e/screens/scenes.json'), 'utf8')).scenes
}

const COLUMN_WIDTH = 360
const COLUMNS = 4
const GAP = 24
const LABEL_HEIGHT = 34
const PADDING = 32

const scenes = await readCatalogue()
if (scenes.length === 0) {
  console.error('contact-sheet: the catalogue is empty; nothing to draw')
  process.exit(1)
}

const tiles = []
for (const scene of scenes) {
  const theme = scene.theme ?? 'light'
  const file = path.join(input, theme, String(scene.viewport), `${scene.name}.png`)
  if (!existsSync(file)) continue
  const meta = await sharp(file).metadata()
  if (!meta.width || !meta.height) continue
  tiles.push({ scene, theme, file, width: meta.width, height: meta.height })
}

if (tiles.length === 0) {
  console.error(`contact-sheet: no screenshots under ${input}; run \`make ui-screens\` first`)
  process.exit(1)
}

const scaled = await Promise.all(
  tiles.map(async (tile) => {
    const height = Math.round((COLUMN_WIDTH / tile.width) * tile.height)
    const buffer = await sharp(tile.file)
      .resize({ width: COLUMN_WIDTH, height, fit: 'fill' })
      .png()
      .toBuffer()
    return { ...tile, buffer, thumbHeight: height }
  }),
)

/**
 * A mosaic, not a grid: screens are different heights (a long corpus page runs past the
 * fold, a queue does not), and a fixed row height would either clip the tall ones or leave
 * a lake of paper under the short ones. Columns are filled independently and the sheet is
 * as tall as the tallest column.
 */
const columns = Array.from({ length: COLUMNS }, () => [])

/** Each screen goes to the currently shortest column, in catalogue order. */
const columnHeights = Array.from({ length: COLUMNS }, () => PADDING)
for (const tile of scaled) {
  const shortest = columnHeights.indexOf(Math.min(...columnHeights))
  columns[shortest].push({ ...tile, column: shortest, top: columnHeights[shortest] })
  columnHeights[shortest] += tile.thumbHeight + LABEL_HEIGHT + GAP
}

const sheetWidth = PADDING * 2 + COLUMNS * COLUMN_WIDTH + (COLUMNS - 1) * GAP
const sheetHeight = Math.max(...columnHeights) + PADDING

const composites = []
for (const column of columns) {
  for (const tile of column) {
    const left = PADDING + tile.column * (COLUMN_WIDTH + GAP)
    composites.push({ input: tile.buffer, left, top: tile.top })

    const caption = `${tile.scene.title} · ${tile.scene.name}`
    const label = Buffer.from(
      `<svg width="${COLUMN_WIDTH}" height="${LABEL_HEIGHT}">
         <text x="0" y="14" font-family="IBM Plex Sans, sans-serif" font-size="12" fill="#191a14">${escapeXml(
           tile.scene.title,
         )}</text>
         <text x="0" y="29" font-family="IBM Plex Mono, monospace" font-size="10" fill="#5b5d50">${escapeXml(
           `${tile.scene.name} · ${tile.theme === 'dark' ? 'ночь' : 'день'} · ${tile.width}px`,
         )}</text>
         <title>${escapeXml(caption)}</title>
       </svg>`,
    )
    composites.push({ input: label, left, top: tile.top + tile.thumbHeight })
  }
}

await sharp({
  create: { width: sheetWidth, height: sheetHeight, channels: 3, background: '#e9eae3' },
})
  .composite(composites)
  .webp({ lossless: true, effort: 6 })
  .toFile(output)

const { size } = await stat(output)
console.log(
  `contact-sheet: ${scaled.length} из ${scenes.length} снимков → ${path.relative(ROOT, output)} (${(size / 1024).toFixed(0)} КБ)`,
)

function escapeXml(text) {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
}
