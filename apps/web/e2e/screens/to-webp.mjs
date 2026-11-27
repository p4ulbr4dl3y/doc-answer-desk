#!/usr/bin/env node
/**
 * The run's pictures, in the format that costs a quarter of the bytes.
 *
 * Two copies of the same frame exist for two different readers.
 *
 * - **PNG** is what Playwright's comparator reads, and nothing else. It stays on disk as the
 *   run's working material and is never committed.
 * - **Lossless WebP** is what a person reads, and what CI publishes as an artefact. Measured
 *   on this product — hairlines, dithered paper, serif text — it is about a quarter of the
 *   PNG size and identical pixel for pixel.
 *
 * Lossy is deliberately not an option. The two things this design is made of, a 1px rule at
 * 1.6:1 and a half-pixel grain, are exactly what a lossy encoder spends its budget
 * smoothing: the picture would still look like a screen and could no longer answer "is the
 * line visible at night?", which is the question the stand exists to ask.
 *
 * Usage: node e2e/screens/to-webp.mjs [--from screens] [--to screens-webp]
 */

import { mkdir, readdir, rm, stat } from 'node:fs/promises'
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

const from = path.resolve(argument('from', path.join(ROOT, 'screens')))
const to = path.resolve(argument('to', path.join(ROOT, 'screens-webp')))

if (!existsSync(from)) {
  console.error(`to-webp: no screens at ${from}; run \`make ui-screens\` first`)
  process.exit(1)
}

// A stale frame is worse than a missing one: it shows a screen the catalogue no longer has.
await rm(to, { recursive: true, force: true })
await mkdir(to, { recursive: true })

let count = 0
let bytes = 0

/** Walk `screens/`, keep the layout, and re-encode every PNG it finds. */
async function walk(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const source = path.join(directory, entry.name)
    if (entry.isDirectory()) {
      await walk(source)
      continue
    }
    if (!entry.name.endsWith('.png')) continue

    const relative = path.relative(from, source).replace(/\.png$/, '.webp')
    const destination = path.join(to, relative)
    await mkdir(path.dirname(destination), { recursive: true })
    await sharp(source).webp({ lossless: true, effort: 6 }).toFile(destination)
    bytes += (await stat(destination)).size
    count += 1
  }
}

await walk(from)
console.log(
  `to-webp: ${count} снимков → ${path.relative(ROOT, to)} (${(bytes / 1024).toFixed(0)} КБ)`,
)
