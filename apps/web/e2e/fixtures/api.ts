import type { Page, Route } from '@playwright/test'

import {
  DOCUMENT_ID,
  DOCUMENTS,
  INFO,
  JOBS,
  KEY_AUDIT,
  KEYS,
  PAGES_BY_DOCUMENT,
  QUALITY_TICKETS,
  REVIEW,
  SCAN,
  SEARCH_HITS,
  SESSION_DOGOVOR,
  SESSION_OTPUSK,
  SESSIONS,
  SOURCES,
} from './corpus'
import { listResponse } from './corpus-list'
import { refuse } from './errors'

/**
 * The API the screenshots are taken against.
 *
 * Every response goes through `page.route`, so the browser under the shutter is the real
 * bundle talking to an imagined server: the same `openapi-fetch` calls, the same query
 * cache, the same rendering. That is what makes a picture evidence — a component test can
 * prove a heading exists, but only the assembled screen shows that the heading and the
 * sheet start on the same x.
 *
 * **Order is the whole trick.** Playwright hands a request to the handler registered
 * *last*, not the first, and `fallback()` moves back towards the earlier ones.
 * the broadest pattern to the narrowest, and the narrow ones — `…/pages`, `…/review`,
 * `…/pages/:index/image` — are registered last, where they win. Registered the other way
 * round, the corpus pattern answers `/documents/:id/pages` with the list, and the
 * screen honestly reports a document that does not exist.
 */

const NAMESPACE = 'default'

type Handler = (route: Route) => Promise<void> | void

const json =
  (body: unknown, status = 200): Handler =>
  (route) =>
    route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })

/**
 * No avatar and no photograph: one transparent pixel. A scan that fails to load would be a
 * broken frame in the corner of an otherwise fine picture, and the raster is not what the
 * stand is photographing.
 */
const TRANSPARENT_GIF = Buffer.from(
  'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7',
  'base64',
)

const EMPTY_PDF = Buffer.from('%PDF-1.4\n%%EOF\n')

export type ApiOptions = {
  /**
   * Who is asking. A `local` token is the desktop app's own and holds every scope; a
   * `token` is a colleague's key, and the scopes decide which screens exist at all (a key
   * without `ask` sees no composer, one without `keys:admin` sees no keys).
   */
  me?: { kind: 'local' | 'token'; name?: string | null; scopes: string[] }
  /** Routed away from the happy path, to picture the error state of one screen. */
  fail?: 'info' | 'documents' | 'session' | 'jobs' | 'keys' | 'forbidden'
  /** A dialogue where the question has been asked and the answer has not arrived. */
  pending?: boolean
}

/** A whole turn as the wire delivers it: retrieval, then text, then the answer. */
function answerStream(query: string, session: string): string {
  const frame = (event: string, data: unknown) =>
    `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`
  const text = 'Срок оплаты — пятое число каждого месяца, следующего за расчётным [9f2a41c8].'
  return [
    frame('step', { step: 1, kind: 'retrieve', query }),
    frame('hits', {
      step: 1,
      kind: 'retrieve',
      query,
      duration_ms: 412,
      hits: SEARCH_HITS.slice(0, 2),
    }),
    frame('step', { step: 2, kind: 'rerank', query }),
    frame('step', { step: 3, kind: 'generate', query }),
    ...(text.match(/\S+\s*/g) ?? []).map((delta) => frame('delta', { text: delta })),
    frame('answer', {
      namespace: NAMESPACE,
      session,
      answer: {
        grounding: 'answerer',
        attrs: {},
        text,
        body: [
          {
            kind: 'text',
            number: 0,
            text: 'Срок оплаты — пятое число каждого месяца, следующего за расчётным ',
          },
          { kind: 'citation', number: 1, text: '' },
          { kind: 'text', number: 0, text: '.' },
        ],
        citations: SEARCH_HITS.slice(0, 1),
        steps: [],
        truncated: false,
        refused: null,
      },
    }),
  ].join('')
}

/**
 * The corpus list, and the one place search and filtering run on the server.
 *
 * `q`, `origin`, `attrs` and the facets are honoured rather than ignored: a picker that
 * types into a list is a screen whose empty state is worth photographing, and a chip that
 * answers with the whole corpus would photograph a filter that does not work (ADR-0065).
 */
const documentsList: Handler = (route) => {
  if (route.request().method() === 'POST') {
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) })
  }
  return route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(listResponse(DOCUMENTS, new URL(route.request().url()), NAMESPACE)),
  })
}

/** One document as a row: the header's title, the delete confirmation, the rename. */
const documentsOne: Handler = (route) => {
  const method = route.request().method()
  if (method === 'DELETE') {
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        namespace: NAMESPACE,
        document_id: DOCUMENT_ID,
        chunks: 28,
      }),
    })
  }
  const id = apiPath(route.request().url()).split('/')[2]
  const document = DOCUMENTS.find((item) => item.document_id === id) ?? DOCUMENTS[0]
  return route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(document),
  })
}

const documentsPages: Handler = (route) => {
  const id = apiPath(route.request().url()).split('/')[2] ?? DOCUMENT_ID
  return route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(PAGES_BY_DOCUMENT(id)),
  })
}

const sessionsOne: Handler = (route) => {
  if (route.request().method() === 'PATCH') {
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(SESSION_DOGOVOR.session),
    })
  }
  if (route.request().method() === 'DELETE') return route.fulfill({ status: 204, body: '' })
  const id = apiPath(route.request().url()).split('/')[2]
  const detail = id === SESSION_OTPUSK.session.session_id ? SESSION_OTPUSK : SESSION_DOGOVOR
  return route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(detail),
  })
}

const keysOne: Handler = (route) => {
  if (route.request().method() === 'DELETE') return route.fulfill({ status: 204, body: '' })
  const id = apiPath(route.request().url()).split('/')[2]
  return route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(KEYS.find((key) => key.id === id) ?? KEYS[0]),
  })
}

const jobsOne: Handler = (route) => {
  const id = apiPath(route.request().url()).split('/')[2]
  return route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(JOBS.find((job) => job.job_id === id) ?? JOBS[0]),
  })
}

/* --- the router ------------------------------------------------------------
 *
 * The page's requests are matched by path and by method, not by glob.
 *
 * A glob was tried first and cost three wrong pictures. Playwright matches a glob against
 * the whole URL and hands the request to the last matching pattern, so a corpus-wide glob
 * swallowed `/documents/:id/pages`; making the patterns narrower made them miss the query
 * string (`/documents?limit=200`); and every one of these words — `search`, `documents`,
 * `jobs` — is also the address of an SPA screen, so a pattern that matched the path also
 * intercepted the page navigation and answered `index.html` with JSON.
 *
 * Matching on `pathname` removes all three at once: a path is either `/documents` or
 * `/documents/:id/pages`, never both, and a navigation is told apart by its resource type.
 */

/**
 * The path a rule matches: the API answers under `/v1`, the rules name the resource.
 *
 * Stripping the prefix here keeps every rule one shape (`^/documents/([^/]+)$`) and the
 * `split('/')[2]` id extraction below correct, instead of teaching forty regexes a version.
 */
function apiPath(url: string): string {
  const { pathname } = new URL(url)
  return pathname.startsWith('/v1/') ? pathname.slice(3) : pathname
}

type Rule = {
  /** `^/documents$`, or `^/documents/([^/]+)/pages$` — anchored, so prefixes never collide. */
  path: RegExp
  method?: string
  handler: (route: Route, params: string[]) => Promise<void> | void
}

const DOC = '/documents/([^/]+)'

/**
 * Wire the imagined service into the page.
 *
 * Call it before `page.goto`; every request the bundle makes afterwards is answered here.
 * The list is explicit rather than a catch-all: a request it does not know reaches the
 * network, fails against nothing, and fails the scene — which is louder than a fallback
 * that answers `{}` and lets a broken screen be photographed.
 */
export async function routeApi(page: Page, options: ApiOptions = {}): Promise<void> {
  const me = options.me ?? { kind: 'local' as const, scopes: ['*'] }
  const fail = options.fail

  const rules: Rule[] = [
    // --- who is asking ----------------------------------------------------
    { path: /^\/me$/, handler: json(me) },

    // --- the pipeline -----------------------------------------------------
    {
      path: /^\/info$/,
      handler: (route) =>
        fail === 'info'
          ? refuse(500, 'InternalError', 'Пайплайн не настроен')(route)
          : json(INFO)(route),
    },

    // --- sources ----------------------------------------------------------
    { path: /^\/sources$/, handler: json(SOURCES) },
    { path: /^\/sources\/scan$/, method: 'POST', handler: json(SCAN) },

    // --- retrieval --------------------------------------------------------
    {
      path: /^\/search$/,
      method: 'POST',
      handler: json({ namespace: NAMESPACE, hits: SEARCH_HITS }),
    },
    {
      path: /^\/ask\/stream$/,
      method: 'POST',
      handler: (route) => {
        const body = route.request().postDataJSON() as { query?: string; session?: string | null }
        return route.fulfill({
          status: 200,
          contentType: 'text/event-stream',
          headers: { 'Cache-Control': 'no-cache' },
          body: answerStream(body.query ?? '', body.session ?? 's-new'),
        })
      },
    },
    { path: /^\/ask\/stop$/, method: 'POST', handler: json({ cancelled: true }) },

    // --- dialogues --------------------------------------------------------
    {
      path: /^\/sessions$/,
      handler: (route) =>
        route.request().method() === 'POST'
          ? json({ namespace: NAMESPACE, session: 's-new', answer: {} })(route)
          : json({ sessions: SESSIONS, next_before: null })(route),
    },
    {
      path: /^\/sessions\/([^/]+)$/,
      handler: (route) =>
        fail === 'session'
          ? refuse(500, 'InternalError', 'Не удалось прочитать диалог')(route)
          : sessionsOne(route),
    },

    // --- the queue --------------------------------------------------------
    {
      path: /^\/jobs$/,
      handler: (route) =>
        fail === 'jobs'
          ? refuse(503, 'ServiceUnavailable', 'Очередь недоступна')(route)
          : json({ jobs: JOBS })(route),
    },
    {
      path: /^\/jobs\/stream$/,
      handler: (route) =>
        route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' }),
    },
    {
      path: /^\/jobs\/([^/]+)\/cancel$/,
      method: 'POST',
      handler: json({ ...JOBS[0], state: 'cancelled' }),
    },
    {
      path: /^\/jobs\/([^/]+)\/retry$/,
      method: 'POST',
      handler: json({ ...JOBS[3], job_id: 'j-2026-1106-03', state: 'queued', error: null }),
    },
    { path: /^\/jobs\/([^/]+)$/, handler: jobsOne },

    // --- keys -------------------------------------------------------------
    {
      path: /^\/keys$/,
      handler: (route) => {
        if (fail === 'keys') return refuse(503, 'ServiceUnavailable', 'Ключи недоступны')(route)
        if (route.request().method() === 'POST') {
          return json({ key: KEYS[0], secret: 'ocr_live_5f2c8a4e9b1d7f30' }, 201)(route)
        }
        return json({ keys: KEYS, stale: 0 })(route)
      },
    },
    { path: /^\/keys\/audit$/, handler: json({ events: KEY_AUDIT }) },
    {
      path: /^\/keys\/([^/]+)\/rotate$/,
      method: 'POST',
      handler: json({ key: KEYS[0], secret: 'ocr_live_5f2c8a4e9b1d7f30' }),
    },
    { path: /^\/keys\/([^/]+)$/, handler: keysOne },

    // --- the corpus -------------------------------------------------------
    {
      path: /^\/documents$/,
      handler: (route) =>
        fail === 'documents'
          ? refuse(503, 'ServiceUnavailable', 'Каталог документов недоступен')(route)
          : // A refusal with a name, not a broken server: the screen says what the access
            // does not include, which is a different sentence from «не удалось».
            fail === 'forbidden'
            ? refuse(403, 'Forbidden', 'not allowed')(route)
            : documentsList(route),
    },
    { path: new RegExp(`^${DOC}$`), handler: documentsOne },
    { path: new RegExp(`^${DOC}/pages$`), handler: documentsPages },
    { path: new RegExp(`^${DOC}/review$`), handler: json(REVIEW) },
    {
      // Find-in-document is answered by the server (`GET …/find`): the corpus fixture has
      // no text index, so every query is the honest «В этом документе совпадений нет».
      path: new RegExp(`^${DOC}/find$`),
      handler: (route, [id]) => {
        const query = new URL(route.request().url()).searchParams.get('q') ?? ''
        return json({
          document_id: id,
          namespace: NAMESPACE,
          query,
          terms: query ? [query] : [],
          matches: [],
          total: 0,
        })(route)
      },
    },
    {
      path: new RegExp(`^${DOC}/reread$`),
      method: 'POST',
      handler: json({ job_id: 'j-reread', state: 'queued' }),
    },
    {
      path: new RegExp(`^${DOC}/reindex$`),
      method: 'POST',
      handler: json({ namespace: NAMESPACE, document_id: DOCUMENT_ID, chunks: 28 }),
    },
    {
      path: new RegExp(`^${DOC}/chunks$`),
      handler: json({ namespace: NAMESPACE, document_id: DOCUMENT_ID, source: '', chunks: [] }),
    },
    {
      path: new RegExp(`^${DOC}/raw$`),
      handler: (route) =>
        route.fulfill({ status: 200, contentType: 'application/pdf', body: EMPTY_PDF }),
    },
    {
      path: new RegExp(`^${DOC}/pages/([^/]+)/image$`),
      handler: (route) =>
        route.fulfill({ status: 200, contentType: 'image/gif', body: TRANSPARENT_GIF }),
    },
    {
      path: new RegExp(`^${DOC}/pages/([^/]+)/layout$`),
      handler: json({ index: 1, revision: 4, blocks: 6, author: 'local', reindex_required: false }),
    },
    {
      path: new RegExp(`^${DOC}/pages/([^/]+)/recognize$`),
      method: 'POST',
      handler: json({
        namespace: NAMESPACE,
        document_id: DOCUMENT_ID,
        index: 1,
        box: [0, 0, 100, 100],
        blocks: [],
      }),
    },
    // --- the Quality Service desk ------------------------------------------
    // One page of tickets with the server's own counts; the export is a file, so it is
    // served as bytes the download button can save. A screen that asks for something this
    // stand does not know fails the scene, which is why both paths are here.
    {
      path: /^\/quality-tickets$/,
      handler: (route) => {
        if (route.request().method() === 'POST') return json(QUALITY_TICKETS[0], 201)(route)
        // The filter is honoured, not ignored: a chip that narrows nothing photographs a
        // screen whose counts and list disagree, and nobody would know which one lied.
        const status = new URL(route.request().url()).searchParams.get('status')
        return json({
          items: QUALITY_TICKETS.filter((ticket) => !status || ticket.status === status),
          open_count: QUALITY_TICKETS.filter((ticket) => ticket.status === 'open').length,
          resolved_count: QUALITY_TICKETS.filter((ticket) => ticket.status === 'resolved').length,
        })(route)
      },
    },
    {
      path: /^\/quality-tickets\/export-sft$/,
      handler: (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/x-ndjson',
          body: '{"messages":[{"role":"user","content":"Кто подписывает опись?"}]}\n',
        }),
    },
    {
      path: /^\/quality-tickets\/([^/]+)$/,
      handler: (route, match) => {
        const ticket = QUALITY_TICKETS.find((row) => row.id === match?.[0])
        return ticket ? json(ticket)(route) : refuse(404, 'NotFound', 'Обращение не найдено')(route)
      },
    },
    {
      path: new RegExp(`^${DOC}/pages/([^/]+)/reread$`),
      method: 'POST',
      handler: json({
        namespace: NAMESPACE,
        document_id: DOCUMENT_ID,
        index: 1,
        chunks: 4,
        blocks: [],
      }),
    },
  ]

  await page.route('**/*', async (route) => {
    const request = route.request()
    // The bundle, the fonts, the favicon: the real files, served by the real server.
    if (request.resourceType() === 'document') return route.fallback()

    const pathname = apiPath(request.url())
    for (const rule of rules) {
      if (rule.method && rule.method !== request.method()) continue
      const match = rule.path.exec(pathname)
      if (!match) continue
      return rule.handler(route, match.slice(1))
    }
    // Not an endpoint this stand knows. Letting it through turns a missing fixture into a
    // visible failure in the picture instead of a silent `{}`.
    return route.fallback()
  })
}

/** A refusal the access gate understands: the visitor has no key yet. */
export async function routeNeedsToken(page: Page): Promise<void> {
  await page.route('**/me', refuse(401, 'Unauthenticated', 'Нужен ключ доступа'))
}
