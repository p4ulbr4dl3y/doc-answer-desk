import { existsSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import Ajv from 'ajv'

import {
  DOCUMENTS,
  INFO,
  JOBS,
  KEYS,
  KEY_AUDIT,
  SEARCH_HITS,
  SESSIONS,
  SOURCES,
} from '../../e2e/fixtures/corpus'

const openapiPath = resolve(dirname(fileURLToPath(import.meta.url)), '../../openapi.json')
const openapi = existsSync(openapiPath)
  ? (JSON.parse(readFileSync(openapiPath, 'utf-8')) as {
      components: { schemas: Record<string, unknown> }
    })
  : null

const rawSchemas = openapi?.components.schemas ?? {}

function deref(value: unknown, seen = new Set<string>()): unknown {
  if (Array.isArray(value)) return value.map((v) => deref(v, seen))
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>
    if (typeof obj.$ref === 'string' && obj.$ref.startsWith('#/components/schemas/')) {
      const name = obj.$ref.slice('#/components/schemas/'.length)
      if (seen.has(name)) return {}
      const next = new Set(seen)
      next.add(name)
      return deref(rawSchemas[name], next)
    }
    const out: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(obj)) out[k] = deref(v, seen)
    return out
  }
  return value
}

const ajv = openapi
  ? new Ajv({ allErrors: true, unknownFormats: 'ignore', validateSchema: false })
  : null
if (ajv) {
  for (const [name, schema] of Object.entries(rawSchemas)) {
    ajv.addSchema(deref(schema) as object, name)
  }
}

function validate(schemaName: string, data: unknown) {
  if (!ajv) throw new Error('openapi.json must exist before running contract checks')
  const fn = ajv.getSchema(schemaName)
  if (!fn) throw new Error(`missing schema ${schemaName}`)
  const ok = fn(data)
  if (!ok) throw new Error(JSON.stringify(fn.errors, null, 2))
  return true
}

describe.runIf(openapi !== null)('e2e fixture contract', () => {
  it('INFO matches PipelineInfo', () => {
    expect(validate('PipelineInfo', INFO)).toBe(true)
  })
  it('DOCUMENTS items match DocumentInfo', () => {
    for (const d of DOCUMENTS) expect(validate('DocumentInfo', d)).toBe(true)
  })
  it('JOBS items match JobStatus', () => {
    for (const j of JOBS) expect(validate('JobStatus', j)).toBe(true)
  })
  it('SESSIONS items match SessionInfo', () => {
    for (const s of SESSIONS) expect(validate('SessionInfo', s)).toBe(true)
  })
  it('SOURCES matches SourcesResponse', () => {
    expect(validate('SourcesResponse', SOURCES)).toBe(true)
  })
  it('SEARCH_HITS items match SearchHit', () => {
    for (const h of SEARCH_HITS) expect(validate('SearchHit', h)).toBe(true)
  })
  it('KEYS items match KeyView', () => {
    for (const k of KEYS) expect(validate('KeyView', k)).toBe(true)
  })
  it('KEY_AUDIT items match AuditEventResponse', () => {
    for (const a of KEY_AUDIT) expect(validate('AuditEventResponse', a)).toBe(true)
  })
})
