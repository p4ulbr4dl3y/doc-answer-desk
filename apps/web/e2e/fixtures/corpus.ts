import type {
  AuditEvent,
  Citation,
  DocumentInfo,
  DocumentReview,
  JobStatus,
  KeyView,
  PagesResponse,
  Page,
  PageBlock,
  PipelineInfo,
  ScanReport,
  SearchHit,
  SessionDetail,
  SessionInfo,
  SessionMessage,
  SourcesResponse,
} from '../../src/api/types'

/**
 * The corpus a screenshot is taken of.
 *
 * Two rules decide what is in here.
 *
 * **It is a corpus, not a placeholder.** Every document has a name a person would give it,
 * a page count that matches its own pages, and text that reads like the document it claims
 * to be. A screen is judged on how it holds *content*, so a fixture of `"Title 1"` and
 * `"Lorem ipsum"` hides exactly the failures worth photographing: a name that does not
 * wrap, a column that cannot hold a date, a snippet that begs the question.
 *
 * **It is the same corpus in every picture.** Ids, page counts and timestamps are
 * deterministic, so a diff between two runs of one commit is a change in the interface. The
 * clock those dates are read against is frozen in `scene.ts`.
 *
 * Nothing here invents a field the schema does not have: these are the wire types the API
 * returns, filled the way the service fills them.
 */

const NAMESPACE = 'default'
const NOW = '2026-11-06T09:40:00.000Z'

/** A citation is a place on a page, so its id is the chunk that holds that place. */
function cite(
  chunk: string,
  document: string,
  page: number,
  snippet: string,
  source: string,
): Citation {
  const info = DOCUMENTS.find((item) => item.document_id === document)
  return {
    chunk_id: chunk,
    document_id: document,
    document_title: info?.title ?? '',
    file_label: info?.file_label ?? '',
    page_count: info?.pages ?? 0,
    page_from: page,
    page_to: page,
    claim: '',
    snippet,
    snippet_plain: snippet,
    source,
    block_ids: [],
    evidence_empty: false,
    evidence_spans: [],
    evidence_terms: [],
    evidence_trivial: false,
    highlight_terms: [],
  }
}

const ARENDA = 'upload:arendnoe-14-2026.pdf'
const USTAV = 'upload:ustav-severny-dvor-2024.pdf'
const OTPUSKA = 'upload:pravila-otpuskov.pdf'
const ZAKUPKI = 'upload:spravochnik-zakupki.pdf'

/**
 * The corpus screen's rows. The array is in id order; the screen asks for the newest first,
 * so `added_at` is what the stand shows: a document from this morning, two that came in one
 * batch yesterday (they read by name), a few from this year and two from the last one.
 * The days are counted from `FROZEN_TIME` (6 November 2026).
 */
export const DOCUMENTS: DocumentInfo[] = [
  {
    document_id: 'doc-arhiv',
    added_at: '2026-09-15T10:05:00Z',
    display_name: 'Порядок передачи документов в архив',
    title: 'Порядок передачи документов в архив',
    source: 'upload:poryadok-arhiv.pdf',
    source_name: 'poryadok-arhiv.pdf',
    file_label: 'poryadok-arhiv.pdf',
    heading: 'Порядок передачи документов в архив',
    page_from: 0,
    page_to: 4,
    pages: 5,
    chunks: 14,
    origin: 'upload',
    title_source: 'ocr',
    content_hash: 'a1'.repeat(32),
    attrs: { collection: 'Регламенты', year: '2025' },
  },
  {
    document_id: 'doc-dogovor-2026',
    added_at: '2026-11-05T12:30:00Z',
    display_name: 'Договор аренды помещения № 14/2026',
    title: 'Договор аренды помещения № 14/2026',
    source: ARENDA,
    source_name: 'arendnoe-14-2026.pdf',
    file_label: 'arendnoe-14-2026.pdf',
    heading: 'ДОГОВОР АРЕНДЫ НЕЖИЛОГО ПОМЕЩЕНИЯ',
    page_from: 0,
    page_to: 5,
    pages: 6,
    chunks: 28,
    origin: 'upload',
    title_source: 'ocr',
    content_hash: 'b2'.repeat(32),
    attrs: { collection: 'Договоры', year: '2026' },
  },
  {
    document_id: 'doc-instrukciya-orgtehnika',
    added_at: '2025-12-02T11:00:00Z',
    display_name: 'Инструкция по охране труда при работе с оргтехникой',
    title: 'Инструкция по охране труда при работе с оргтехникой',
    source: 'upload:ohrana-truda-orgtehnika.pdf',
    source_name: 'ohrana-truda-orgtehnika.pdf',
    file_label: 'ohrana-truda-orgtehnika.pdf',
    heading: 'ИНСТРУКЦИЯ ПО ОХРАНЕ ТРУДА',
    page_from: 0,
    page_to: 8,
    pages: 9,
    chunks: 41,
    origin: 'upload',
    title_source: 'ocr',
    content_hash: 'c3'.repeat(32),
    attrs: { collection: 'Охрана труда', year: '2024' },
  },
  {
    document_id: 'doc-otpuska',
    added_at: '2026-10-28T09:15:00Z',
    display_name: 'Правила предоставления отпусков',
    title: 'Правила предоставления отпусков',
    source: OTPUSKA,
    source_name: 'pravila-otpuskov.pdf',
    file_label: 'pravila-otpuskov.pdf',
    heading: 'ПРАВИЛА ПРЕДОСТАВЛЕНИЯ ЕЖЕГОДНЫХ ОТПУСКОВ',
    page_from: 0,
    page_to: 3,
    pages: 4,
    chunks: 12,
    origin: 'upload',
    title_source: 'ocr',
    content_hash: 'd4'.repeat(32),
    attrs: { collection: 'Кадры', year: '2025' },
  },
  {
    document_id: 'doc-rekvizity',
    added_at: '2026-11-06T08:12:00Z',
    display_name: 'Реквизиты для перечислений',
    title: 'Реквизиты для перечислений',
    source: 'upload:rekvizity-2026.pdf',
    source_name: 'rekvizity-2026.pdf',
    file_label: 'rekvizity-2026.pdf',
    heading: 'Реквизиты',
    page_from: 0,
    page_to: 0,
    pages: 1,
    chunks: 3,
    origin: 'upload',
    title_source: 'uploader',
    content_hash: 'e5'.repeat(32),
    attrs: { collection: 'Бухгалтерия', year: '2026' },
  },
  {
    document_id: 'doc-soglashenie',
    added_at: '2026-11-05T12:30:00Z',
    display_name: 'Соглашение о расторжении № 3',
    title: 'Соглашение о расторжении № 3',
    source: 'upload:soglashenie-3.pdf',
    source_name: 'soglashenie-3.pdf',
    file_label: 'soglashenie-3.pdf',
    heading: 'СОГЛАШЕНИЕ О РАСТОРЖЕНИИ',
    page_from: 0,
    page_to: 1,
    pages: 2,
    chunks: 6,
    origin: 'upload',
    title_source: 'ocr',
    content_hash: 'f6'.repeat(32),
    attrs: { collection: 'Договоры', year: '2026' },
  },
  {
    document_id: 'doc-spravochnik-zakupki',
    added_at: '2026-09-15T10:05:00Z',
    display_name: 'Справочник по закупкам и снабжению',
    title: 'Справочник по закупкам и снабжению',
    source: ZAKUPKI,
    source_name: 'spravochnik-zakupki.pdf',
    file_label: 'spravochnik-zakupki.pdf',
    heading: 'Справочник по закупкам',
    page_from: 0,
    page_to: 11,
    pages: 12,
    chunks: 57,
    origin: 'upload',
    title_source: 'ocr',
    content_hash: '07'.repeat(32),
    attrs: { collection: 'Снабжение', year: '2025' },
  },
  {
    document_id: 'doc-ustav-2024',
    added_at: '2025-03-11T13:40:00Z',
    display_name: 'Устав общества с ограниченной ответственностью «Северный двор»',
    title: 'Устав общества с ограниченной ответственностью «Северный двор»',
    source: USTAV,
    source_name: 'ustav-severny-dvor-2024.pdf',
    file_label: 'ustav-severny-dvor-2024.pdf',
    heading: 'УСТАВ ОБЩЕСТВА С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ',
    page_from: 0,
    page_to: 17,
    pages: 18,
    chunks: 96,
    origin: 'connector',
    title_source: 'ocr',
    content_hash: '18'.repeat(32),
    attrs: { collection: 'Учредительные', year: '2024' },
  },
]

/** The row a screen opens by default. */
export const DOCUMENT_ID = 'doc-dogovor-2026'

/* --- pages -----------------------------------------------------------------*/

const BBOX: [number, number, number, number] = [72, 96, 523, 700]

function text(id: string, body: string): PageBlock {
  return {
    block_id: id,
    bbox: BBOX,
    kind: 'paragraph',
    tight: false,
    type: 'text',
    text: body,
    text_plain: body,
    tables: [],
  }
}

function title(id: string, body: string): PageBlock {
  return {
    block_id: id,
    bbox: [72, 60, 523, 92],
    kind: 'heading',
    tight: false,
    type: 'title',
    text: body,
    text_plain: body,
    tables: [],
  }
}

function table(id: string, rows: string[][], header = true): PageBlock {
  const plain = rows.map((row) => row.join(' | ')).join('\n')
  return {
    block_id: id,
    bbox: BBOX,
    kind: 'table',
    tight: false,
    type: 'table',
    text: plain,
    text_plain: plain,
    tables: [
      {
        has_header: header,
        column_aligns: [],
        column_kinds: [],
        total_rows: [],
        slack_column: null,
        rows: rows.map((cells, index) => ({
          cells: cells.map((cell) => ({
            text: cell,
            header: header && index === 0,
            numeric: false,
            colspan: 1,
            rowspan: 1,
          })),
        })),
      },
    ],
  }
}

const ARENDA_PAGE_1: Page = {
  index: 0,
  width: 595,
  height: 842,
  blocks: [
    title('b-1', 'ДОГОВОР АРЕНДЫ НЕЖИЛОГО ПОМЕЩЕНИЯ № 14/2026'),
    text('b-2', 'г. Архангельск\t\t\t\t\t\t06 февраля 2026 г.'),
    text(
      'b-3',
      'Общество с ограниченной ответственностью «Северный двор», именуемое в дальнейшем «Арендодатель», в лице генерального директора Власова Петра Ильича, действующего на основании устава, с одной стороны, и индивидуальный предприниматель Соколова Мария Андреевна, именуемая в дальнейшем «Арендатор», с другой стороны, заключили настоящий договор о нижеследующем.',
    ),
    text('b-4', '1. Предмет договора'),
    text(
      'b-5',
      '1.1. Арендодатель передаёт, а Арендатор принимает во временное владение и пользование нежилое помещение общей площадью 84,6 кв. м, расположенное по адресу: г. Архангельск, пр. Троицкий, д. 96, пом. 3-Н.',
    ),
    text(
      'b-6',
      '1.2. Помещение передаётся для размещения офиса. Использование помещения для иных целей допускается только с письменного согласия Арендодателя.',
    ),
  ],
}

const ARENDA_PAGE_2: Page = {
  index: 1,
  width: 595,
  height: 842,
  blocks: [
    text('b-7', '2. Арендная плата и порядок расчётов'),
    text(
      'b-8',
      '2.1. Арендная плата составляет 96 400 рублей в месяц и включает стоимость коммунальных услуг, за исключением электроэнергии.',
    ),
    text(
      'b-9',
      '2.2. Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя.',
    ),
    table('b-10', [
      ['Период', 'Сумма, руб.', 'Срок оплаты'],
      ['Январь 2026', '96 400', '05.02.2026'],
      ['Февраль 2026', '96 400', '05.03.2026'],
      ['Март 2026', '96 400', '05.04.2026'],
    ]),
    text(
      'b-11',
      '2.3. При просрочке оплаты Арендатор уплачивает пеню в размере 0,1 % от суммы задолженности за каждый день просрочки.',
    ),
  ],
}

const ARENDA_PAGE_3: Page = {
  index: 2,
  width: 595,
  height: 842,
  blocks: [
    text('b-12', '3. Срок действия договора'),
    text(
      'b-13',
      '3.1. Договор вступает в силу с момента подписания и действует до 31 января 2027 года.',
    ),
    text(
      'b-14',
      '3.2. Арендатор, надлежащим образом исполнявший свои обязанности, имеет преимущественное право на заключение договора на новый срок. Уведомление о желании продлить договор подаётся не позднее чем за 60 календарных дней до окончания срока.',
    ),
    text('b-15', '4. Ответственность сторон'),
    text(
      'b-16',
      '4.1. Стороны несут ответственность за неисполнение обязательств в соответствии с действующим законодательством Российской Федерации.',
    ),
  ],
}

const OTPUSKA_PAGE_1: Page = {
  index: 0,
  width: 595,
  height: 842,
  blocks: [
    title('b-1', 'ПРАВИЛА ПРЕДОСТАВЛЕНИЯ ЕЖЕГОДНЫХ ОТПУСКОВ'),
    text(
      'b-2',
      '1.1. Ежегодный основной оплачиваемый отпуск предоставляется работникам продолжительностью 28 календарных дней.',
    ),
    text(
      'b-3',
      '1.2. Право на использование отпуска за первый год работы возникает у работника по истечении шести месяцев его непрерывной работы в обществе.',
    ),
    text(
      'b-4',
      '1.3. График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон.',
    ),
    table('b-5', [
      ['Категория', 'Дней', 'Основание'],
      ['Основной', '28', 'ст. 115 ТК РФ'],
      ['Инвалиды', '30', 'ст. 23 № 181-ФЗ'],
      ['Несовершеннолетние', '31', 'ст. 267 ТК РФ'],
    ]),
  ],
}

/** The canonical pages of the open document: a title page, a table, and a rule. */
const PAGES: Record<string, Page[]> = {
  'doc-dogovor-2026': [ARENDA_PAGE_1, ARENDA_PAGE_2, ARENDA_PAGE_3],
  'doc-otpuska': [OTPUSKA_PAGE_1],
}

function pagesResponse(documentId: string): PagesResponse {
  const document = DOCUMENTS.find((item) => item.document_id === documentId) ?? DOCUMENTS[0]!
  const pages = PAGES[documentId] ?? [
    {
      index: 0,
      width: 595,
      height: 842,
      blocks: [text('b-1', 'Страница не распознана: документ обрабатывается.')],
    },
  ]
  return {
    namespace: NAMESPACE,
    document_id: document.document_id,
    source: document.source,
    source_name: document.source_name,
    file_label: document.file_label,
    content_hash: document.content_hash,
    media_type: 'application/pdf',
    display_name: document.display_name,
    title: document.title,
    title_source: document.title_source,
    heading: document.heading,
    origin: document.origin,
    page_count: document.page_to - document.page_from + 1,
    has_scan: true,
    leading_title_block_id: '',
    outline: [],
    pages,
    readings: [],
  }
}

export const PAGES_BY_DOCUMENT = pagesResponse

/** The review: the pages a person should look at, and why the server thinks so. */
export const REVIEW: DocumentReview = {
  namespace: NAMESPACE,
  document_id: 'doc-dogovor-2026',
  checked: 2,
  corrected: 1,
  pages: [
    { index: 1, revision: 3, words: 'сорок', note: '', reasons: ['order', 'boxes'] },
    { index: 2, revision: 3, words: 'сто', note: 'Счёт не распознан', reasons: ['empty'] },
  ],
}

/* --- dialogues -------------------------------------------------------------*/

const dogovor1 = cite(
  '9f2a41c8',
  'doc-dogovor-2026',
  1,
  'Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя.',
  ARENDA,
)
const dogovor2 = cite(
  '3c7d90b2',
  'doc-dogovor-2026',
  1,
  'При просрочке оплаты Арендатор уплачивает пеню в размере 0,1 % от суммы задолженности за каждый день просрочки.',
  ARENDA,
)
const dogovor3 = cite(
  'e41b6f07',
  'doc-dogovor-2026',
  0,
  'Помещение передаётся для размещения офиса. Использование помещения для иных целей допускается только с письменного согласия Арендодателя.',
  ARENDA,
)
const otpusk1 = cite(
  '2a8c5d31',
  'doc-otpuska',
  0,
  'График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон.',
  OTPUSKA,
)

function question(seq: number, when: string, textBody: string): SessionMessage {
  return {
    seq,
    role: 'user',
    text: textBody,
    body: [],
    ts: when,
    citations: [],
    steps: [],
    grounding: 'answerer',
    refused: null,
    escalation: null,
    fragments_cut: false,
    truncated: false,
    decision: '',
    clarify_options: [],
    ticket_id: '',
    ticket_number: '',
    ticket_email_to: '',
    ticket_email_subject: '',
  }
}

function answer(
  seq: number,
  when: string,
  textBody: string,
  citations: Citation[],
  extra: Partial<SessionMessage> = {},
): SessionMessage {
  const {
    body = [],
    fragments_cut = false,
    truncated = false,
    decision = '',
    clarify_options = [],
    ticket_id = '',
    ticket_number = '',
    ticket_email_to = '',
    ticket_email_subject = '',
    ...rest
  } = extra
  return {
    seq,
    role: 'assistant',
    text: textBody,
    body,
    ts: when,
    citations,
    steps: [],
    grounding: 'answerer',
    refused: null,
    escalation: null,
    fragments_cut,
    truncated,
    decision,
    clarify_options,
    ticket_id,
    ticket_number,
    ticket_email_to,
    ticket_email_subject,
    ...rest,
  }
}

export const SESSION_DOGOVOR: SessionDetail = {
  session: {
    session_id: 's-arenda',
    namespace: NAMESPACE,
    title: 'Сроки оплаты по договору аренды',
    model: 'qwen3-32b',
    pipeline_hash: 'p7f3c1',
    started_at: '2026-11-06T06:12:00.000Z',
  },
  questions_before: 0,
  next_before: null,
  messages: [
    question(
      1,
      '2026-11-06T06:12:00.000Z',
      'Какие сроки оплаты по договору аренды помещения № 14/2026?',
    ),
    answer(
      2,
      '2026-11-06T06:12:09.000Z',
      'Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным [9f2a41c8]. Плата составляет 96 400 рублей в месяц и включает коммунальные услуги, кроме электроэнергии.\n\nЗа просрочку начисляется пеня 0,1 % от суммы задолженности за каждый день [3c7d90b2].',
      [dogovor1, dogovor2],
      {
        body: [
          {
            kind: 'text',
            number: 0,
            text: 'Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным ',
          },
          { kind: 'citation', number: 1, text: '' },
          {
            kind: 'text',
            number: 0,
            text: '. Плата составляет 96 400 рублей в месяц и включает коммунальные услуги, кроме электроэнергии.\n\nЗа просрочку начисляется пеня 0,1 % от суммы задолженности за каждый день ',
          },
          { kind: 'citation', number: 2, text: '' },
          { kind: 'text', number: 0, text: '.' },
        ],
      },
    ),
    question(3, '2026-11-06T07:04:00.000Z', 'А можно ли использовать помещение под склад?'),
    answer(
      4,
      '2026-11-06T07:04:07.000Z',
      'Помещение передаётся для размещения офиса. Использование под склад потребует письменного согласия Арендодателя [e41b6f07].',
      [dogovor3],
      {
        body: [
          {
            kind: 'text',
            number: 0,
            text: 'Помещение передаётся для размещения офиса. Использование под склад потребует письменного согласия Арендодателя ',
          },
          { kind: 'citation', number: 1, text: '' },
          { kind: 'text', number: 0, text: '.' },
        ],
      },
    ),
    question(5, '2026-11-06T08:31:00.000Z', 'Когда заканчивается договор?'),
    answer(6, '2026-11-06T08:31:06.000Z', 'Договор действует до 31 января 2027 года.', [], {
      refused: true,
      escalation: {
        answerer: 'deep',
        error: '',
        first_refusal: 'В предоставленных фрагментах нет условий о сроке действия договора.',
        outcome: 'answered',
        prior_chunks: 8,
        seconds: 46,
      },
    }),
  ],
}

/** A second dialogue, so the recent list and the index have more than one row. */
export const SESSION_OTPUSK: SessionDetail = {
  session: {
    session_id: 's-otpusk',
    namespace: NAMESPACE,
    title: 'Как оформить отпуск',
    model: 'qwen3-32b',
    pipeline_hash: 'p7f3c1',
    started_at: '2026-11-05T13:20:00.000Z',
  },
  questions_before: 0,
  next_before: null,
  messages: [
    question(
      1,
      '2026-11-05T13:20:00.000Z',
      'За сколько дней до начала года утверждают график отпусков?',
    ),
    answer(
      2,
      '2026-11-05T13:20:05.000Z',
      'График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон [2a8c5d31].',
      [otpusk1],
      {
        body: [
          {
            kind: 'text',
            number: 0,
            text: 'График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон ',
          },
          { kind: 'citation', number: 1, text: '' },
          { kind: 'text', number: 0, text: '.' },
        ],
      },
    ),
  ],
}

export const SESSIONS: SessionInfo[] = [
  SESSION_DOGOVOR.session,
  SESSION_OTPUSK.session,
  {
    session_id: 's-arhiv',
    namespace: NAMESPACE,
    title: 'Сроки хранения документов',
    model: 'qwen3-32b',
    pipeline_hash: 'p7f3c1',
    started_at: '2026-11-04T09:05:00.000Z',
  },
  {
    session_id: 's-ustav',
    namespace: NAMESPACE,
    title: 'Полномочия директора по уставу',
    model: 'qwen3-32b',
    pipeline_hash: 'p7f3c1',
    started_at: '2026-11-02T15:44:00.000Z',
  },
  {
    session_id: 's-zakupki',
    namespace: NAMESPACE,
    title: 'Порог закупки без тендера',
    model: 'qwen3-32b',
    pipeline_hash: 'p7f3c1',
    started_at: '2026-10-29T08:10:00.000Z',
  },
]

/* --- the queue --------------------------------------------------------------*/

export const JOBS: JobStatus[] = [
  {
    job_id: 'j-2026-1106-01',
    kind: 'upload',
    state: 'running',
    stage: 'ocr',
    current: 'Страница 7 из 12',
    processed: 7,
    total: 12,
    targets: ['uchet-2026.pdf', 'akt-sverki-q3.pdf'],
    target_labels: ['uchet-2026.pdf', 'akt-sverki-q3.pdf'],
    created_at: '2026-11-06T09:31:00.000Z',
    started_at: '2026-11-06T09:31:04.000Z',
    finished_at: null,
    error: null,
    error_code: '',
    failures: [],
    documents: [],
    retry_of: '',
    batch_action: '',
    batch_ids: [],
    reread_id: '',
    reread_thorough: false,
    units: [],
  },
  {
    job_id: 'j-2026-1106-02',
    kind: 'upload',
    state: 'partial',
    stage: 'chunk',
    current: '',
    processed: 3,
    total: 3,
    targets: ['soglashenie-3.pdf', 'rekvizity-2026.pdf', 'protokol-12.pdf'],
    target_labels: ['soglashenie-3.pdf', 'rekvizity-2026.pdf', 'protokol-12.pdf'],
    created_at: '2026-11-06T08:02:00.000Z',
    started_at: '2026-11-06T08:02:01.000Z',
    finished_at: '2026-11-06T08:04:12.000Z',
    error: null,
    error_code: '',
    failures: [
      {
        error: 'Файл защищён паролем — не удалось открыть',
        error_code: 'password_protected',
        target: 'protokol-12.pdf',
      },
    ],
    documents: [],
    retry_of: '',
    batch_action: '',
    batch_ids: [],
    reread_id: '',
    reread_thorough: false,
    units: [],
  },
  {
    job_id: 'j-2026-1105-04',
    kind: 'corpus',
    state: 'done',
    stage: 'index',
    current: '',
    processed: 8,
    total: 8,
    targets: ['Корпус', 'default'],
    target_labels: ['Корпус', 'default'],
    created_at: '2026-11-05T19:12:00.000Z',
    started_at: '2026-11-05T19:12:00.000Z',
    finished_at: '2026-11-05T19:18:40.000Z',
    error: null,
    error_code: '',
    failures: [],
    documents: [],
    retry_of: '',
    batch_action: '',
    batch_ids: [],
    reread_id: '',
    reread_thorough: false,
    units: [],
  },
  {
    job_id: 'j-2026-1104-02',
    kind: 'sources',
    state: 'failed',
    stage: 'fetch',
    current: '',
    processed: 0,
    total: 1,
    targets: ['folder:/srv/documents'],
    target_labels: ['documents'],
    created_at: '2026-11-04T10:00:00.000Z',
    started_at: '2026-11-04T10:00:01.000Z',
    finished_at: '2026-11-04T10:00:31.000Z',
    error: 'Нет доступа к каталогу: /srv/documents',
    error_code: 'permanent',
    failures: [],
    documents: [],
    retry_of: '',
    batch_action: '',
    batch_ids: [],
    reread_id: '',
    reread_thorough: false,
    units: [],
  },
]

export const SOURCES: SourcesResponse = {
  namespace: NAMESPACE,
  connector: 'filesystem',
  location: '/srv/documents',
  sources: [
    {
      uri: 'folder:/srv/documents/Договоры',
      title: 'Договоры',
      document_id: 'doc-dogovor-2026',
      pages: 6,
      chunks: 28,
      size: 486_211,
    },
    {
      uri: 'folder:/srv/documents/Регламенты',
      title: 'Регламенты',
      document_id: 'doc-arhiv',
      pages: 5,
      chunks: 14,
      size: 201_774,
    },
  ],
}

export const SCAN: ScanReport = {
  namespace: NAMESPACE,
  scanned_at: '2026-11-06T09:20:00.000Z',
  added: [{ uri: 'folder:/srv/documents/Приказы', document_id: '', state: 'added' }],
  changed: [
    {
      uri: 'folder:/srv/documents/Договоры/arendnoe-14-2026.pdf',
      document_id: 'doc-dogovor-2026',
      state: 'changed',
    },
  ],
  missing: [],
  unchanged: [
    {
      uri: 'folder:/srv/documents/Уставы/ustav-severny-dvor-2024.pdf',
      document_id: 'doc-ustav-2024',
      state: 'unchanged',
    },
  ],
}

/* --- search -----------------------------------------------------------------*/

export const SEARCH_HITS: SearchHit[] = [
  {
    chunk_id: '9f2a41c8',
    document_id: 'doc-dogovor-2026',
    file_label: 'arendnoe-14-2026.pdf',
    page_from: 1,
    page_to: 1,
    score: 0.87,
    score_kind: 'cosine',
    matched: true,
    block_ids: [],
    table: false,
    source: ARENDA,
    text: 'Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя.',
    text_plain:
      'Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя.',
    snippet:
      '2.2. Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя. 2.3. При просрочке оплаты Арендатор уплачивает пеню в размере 0,1 % от суммы задолженности.',
    snippet_plain:
      '2.2. Арендная плата вносится не позднее 5-го числа каждого месяца, следующего за расчётным, на расчётный счёт Арендодателя. 2.3. При просрочке оплаты Арендатор уплачивает пеню в размере 0,1 % от суммы задолженности.',
    highlight_terms: ['арендная', 'плата'],
    snippet_highlights: [],
  },
  {
    chunk_id: '2a8c5d31',
    document_id: 'doc-otpuska',
    file_label: 'pravila-otpuskov.pdf',
    page_from: 0,
    page_to: 0,
    score: 0.74,
    score_kind: 'cosine',
    matched: true,
    block_ids: [],
    table: false,
    source: OTPUSKA,
    text: 'График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон.',
    text_plain:
      'График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон.',
    snippet:
      '1.3. График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон.',
    snippet_plain:
      '1.3. График отпусков утверждается не позднее чем за две недели до начала календарного года и обязателен для обеих сторон.',
    highlight_terms: ['график', 'отпусков'],
    snippet_highlights: [],
  },
  {
    chunk_id: '5b02e7fa',
    document_id: 'doc-spravochnik-zakupki',
    file_label: 'spravochnik-zakupki.pdf',
    page_from: 4,
    page_to: 4,
    score: 0.69,
    score_kind: 'bm25',
    matched: true,
    block_ids: [],
    table: false,
    source: ZAKUPKI,
    text: 'Закупка на сумму до 600 000 рублей проводится без проведения тендера, по трём коммерческим предложениям.',
    text_plain:
      'Закупка на сумму до 600 000 рублей проводится без проведения тендера, по трём коммерческим предложениям.',
    snippet:
      '4.2. Закупка на сумму до 600 000 рублей проводится без проведения тендера, по трём коммерческим предложениям, полученным от разных поставщиков.',
    snippet_plain:
      '4.2. Закупка на сумму до 600 000 рублей проводится без проведения тендера, по трём коммерческим предложениям, полученным от разных поставщиков.',
    highlight_terms: ['закупка', 'тендера'],
    snippet_highlights: [],
  },
]

/* --- access ------------------------------------------------------------------*/

export const KEYS: KeyView[] = [
  {
    id: 'k-01',
    name: 'Интеграция с 1С',
    hint: 'ocr_…7fa2',
    scopes: ['ask', 'search', 'sessions:read'],
    status: 'active',
    created_at: '2026-09-14T08:00:00.000Z',
    created_by: 'local',
    last_used_at: '2026-11-06T09:12:00.000Z',
    expires_at: null,
    revoked_at: null,
    usage: { questions: 1284, searches: 4021, uploads: 0, requests: 5305, refusals: 96 },
  },
  {
    id: 'k-02',
    name: 'Скрипт выгрузки отчётов',
    hint: 'ocr_…19cd',
    scopes: ['search', 'sessions:read'],
    status: 'expired',
    created_at: '2026-04-02T11:30:00.000Z',
    created_by: 'local',
    last_used_at: '2026-08-30T17:45:00.000Z',
    expires_at: '2026-09-01T00:00:00.000Z',
    revoked_at: null,
    usage: { questions: 0, searches: 812, uploads: 0, requests: 812, refusals: 0 },
  },
  {
    id: 'k-03',
    name: 'Стажёр — временный доступ',
    hint: 'ocr_…b4e1',
    scopes: ['ask', 'search'],
    status: 'revoked',
    created_at: '2026-06-11T09:15:00.000Z',
    created_by: 'local',
    last_used_at: '2026-06-24T13:02:00.000Z',
    expires_at: null,
    revoked_at: '2026-06-30T10:00:00.000Z',
    usage: { questions: 41, searches: 88, uploads: 0, requests: 129, refusals: 3 },
  },
]

export const KEY_AUDIT: AuditEvent[] = [
  {
    key_id: 'k-01',
    name: 'Интеграция с 1С',
    action: 'create',
    actor: 'local',
    at: '2026-09-14T08:00:00.000Z',
    detail: '',
  },
  {
    key_id: 'k-02',
    name: 'Скрипт выгрузки отчётов',
    action: 'revoke',
    actor: 'local',
    at: '2026-09-01T00:00:00.000Z',
    detail: 'истёк срок',
  },
  {
    key_id: 'k-03',
    name: 'Стажёр — временный доступ',
    action: 'revoke',
    actor: 'local',
    at: '2026-06-30T10:00:00.000Z',
    detail: '',
  },
]

/* --- the pipeline ------------------------------------------------------------*/

export const INFO: PipelineInfo = {
  namespace: NAMESPACE,
  corpus: 'default',
  corpus_version: '2026.11.06-1',
  index_hash: 'i9a3',
  pipeline_hash: 'p7f3c1',
  escalation: 'auto',
  ocr_thorough: false,
  stages: [
    { port: 'ocr', plugin: 'docling' },
    { port: 'embed', plugin: 'bge-m3' },
    { port: 'store', plugin: 'pgvector' },
    { port: 'answer', plugin: 'qwen3-32b' },
    { port: 'answer', plugin: 'deep-reader' },
  ],
}

/** The frozen instant, exported so a fixture can date a row relative to it. */
export const FIXTURE_NOW = NOW

/* --- the Quality Service ------------------------------------------------------*/

/**
 * Two tickets as the desk lists them: one question still waiting for a person, and one the
 * Service answered and published into the knowledge base.
 *
 * Both carry the letter that was sent, because the desk's inspector offers it as a
 * disclosure and a picture of an empty letter would prove nothing. The resolved one names a
 * regulation from `DOCUMENTS`, so the queue row and the ticket beside it agree.
 */
export const QUALITY_TICKETS = [
  {
    id: 'sk-0004',
    number: 'СК-0004',
    status: 'open',
    topic: 'Срок согласования нестандартного SLA',
    question: 'Каков срок согласования нестандартного SLA облачного провайдера?',
    assistant_note: 'В действующих регламентах нет правила для облачных SLA.',
    session_id: 's-dogovor',
    dialogue: [
      {
        role: 'user',
        text: 'Каков срок согласования нестандартного SLA облачного провайдера?',
      },
      {
        role: 'assistant',
        text: 'В регламенте срок для облачных провайдеров не указан.',
      },
    ],
    created_by: 'token:employee',
    created_at: '2026-11-25T09:12:00Z',
    email_to: 'quality-desk@softline.example',
    email_subject: '[Служба качества №СК-0004] Срок согласования нестандартного SLA',
    email_body:
      'Здравствуйте, коллеги из Службы качества!\n\n' +
      'Зарегистрировано автоматическое обращение №СК-0004.\n' +
      'Тема: Срок согласования нестандартного SLA\n\n' +
      'Текущий вопрос сотрудника:\n' +
      'Каков срок согласования нестандартного SLA облачного провайдера?',
    email_delivery: 'outbox',
    specialist_answer: '',
    regulation_document_id: '',
    regulation_title: '',
    section_ref: '',
    ruling_document_id: '',
    resolved_by: '',
    resolved_at: '',
  },
  {
    id: 'sk-0003',
    number: 'СК-0003',
    status: 'resolved',
    topic: 'Порядок передачи документов в архив',
    question: 'Кто подписывает опись при передаче дел в архив?',
    assistant_note: 'В регламенте назван отдел, но не названа подпись.',
    session_id: 's-dogovor',
    dialogue: [
      { role: 'user', text: 'Кто подписывает опись при передаче дел в архив?' },
      { role: 'assistant', text: 'В регламенте подпись не названа.' },
    ],
    created_by: 'token:employee',
    created_at: '2026-11-24T14:30:00Z',
    email_to: 'quality-desk@softline.example',
    email_subject: '[Служба качества №СК-0003] Порядок передачи документов в архив',
    email_body: 'Здравствуйте, коллеги из Службы качества!\n\nОбращение №СК-0003.',
    email_delivery: 'outbox',
    specialist_answer:
      'Опись подписывает руководитель структурного подразделения, передающего дела, и ' +
      'заверяет начальник архива.',
    regulation_document_id: 'doc-arhiv',
    regulation_title: 'Порядок передачи документов в архив — Разъяснение №СК-0003',
    section_ref: 'Раздел 4, п. 4.2',
    ruling_document_id: 'doc-ruling-0003',
    resolved_by: 'token:quality',
    resolved_at: '2026-11-25T11:05:00Z',
  },
]
