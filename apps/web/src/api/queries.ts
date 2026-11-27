/**
 * The data layer, one module per aggregate.
 *
 * `Documents` is the corpus and its names, `pages` is one document's pages and their
 * corrections, `sessions` is the dialogue journal and the live answer, `jobs` is the queue,
 * `search` is retrieval without the answerer, `access` is keys, `me` is the principal,
 * `pipeline` is what the built pipeline can do. Each module owns the keys it reads
 * (`@/api/keys`); this barrel keeps the public import path stable, so splitting the layer
 * moved no caller.
 */

export * from './keys'
export * from './queries/access'
export * from './queries/documents'
export * from './queries/jobs'
export * from './queries/me'
export * from './queries/pages'
export * from './queries/pipeline'
export * from './queries/search'
export * from './queries/sessions'
