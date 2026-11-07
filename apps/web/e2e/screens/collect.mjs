#!/usr/bin/env node
/**
 * Put the run's screenshots where a person can find them.
 *
 * Playwright names a baseline after the test and the project (`corpus-1440-chromium-linux.png`)
 * and keeps every theme in one directory. That is the right shape for comparing, and the
 * wrong shape for reading: a reviewer wants "the dark 1440 pass", not a flat list of
 * twenty-five names with a platform suffix.
 *
 * This copies the run into `screens/<theme>/<width>/<name>.png` — the layout `scenes.json`
 * describes — so the folder reads as a catalogue and the contact sheet has something to
 * walk. The PNGs stay PNG: Playwright's comparator reads nothing else. The one thing this
 * repository keeps as WebP is the contact sheet, where the format costs nothing and saves
 * three quarters of the bytes.
 *
 * Usage: node e2e/screens/collect.mjs [--from <snapshot dir>] [--to screens]
 */

import { copyFile, mkdir, readdir, rm } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import path from 'node:path'
import process from 'node:process'

const HERE = path.dirname(new URL(import.meta.url).pathname)
const ROOT = path.resolve(HERE, '../..')

function argument(name, fallback) {
  const at = process.argv.indexOf(`--${name}`)
  return at === -1 ? fallback : process.argv[at + 1]
}

const from = path.resolve(argument('from', path.join(ROOT, 'e2e/screens.spec.ts-snapshots')))
const to = path.resolve(argument('to', path.join(ROOT, 'screens')))

if (!existsSync(from)) {
  console.error(`collect: no run at ${from}; take the screenshots first`)
  process.exit(1)
}

const catalogue = JSON.parse(
  await (
    await import('node:fs/promises')
  ).readFile(path.join(ROOT, 'e2e/screens/scenes.json'), 'utf8'),
)
const SCENES = catalogue.scenes

/** `corpus-1440-chromium-linux.png` is the scene `corpus-1440` on this platform. */
function sceneOf(file) {
  const stem = file.replace(/-chromium-[a-z0-9]+\.png$/, '.png').replace(/\.png$/, '')
  return SCENES.find((scene) => scene.name === stem) ?? null
}

const files = (await readdir(from)).filter((file) => file.endsWith('.png'))

// A stale picture is worse than a missing one: it shows a screen the catalogue no longer
// has, under a name a reviewer will believe.
await rm(to, { recursive: true, force: true })

let copied = 0
const unknown = []
for (const file of files) {
  const scene = sceneOf(file)
  if (!scene) {
    unknown.push(file)
    continue
  }
  const theme = scene.theme ?? 'light'
  const destination = path.join(to, theme, String(scene.viewport), `${scene.name}.png`)
  await mkdir(path.dirname(destination), { recursive: true })
  await copyFile(path.join(from, file), destination)
  copied += 1
}

if (unknown.length > 0) {
  // Not a failure: a snapshot can outlive the scene that made it while a branch is in
  // flight. It is reported so the stale file is deleted rather than shipped.
  console.warn(`collect: ${unknown.length} снимков без сцены в каталоге: ${unknown.join(', ')}`)
}
console.log(`collect: ${copied} из ${SCENES.length} сцен → ${path.relative(ROOT, to)}`)
